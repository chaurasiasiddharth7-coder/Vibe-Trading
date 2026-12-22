"""Order block suggestion desk: Liquidity Board, Market X-Ray and order block charts.

A suggestion engine, not a strategy. It ranks stocks and shows each one's nearest order block with a plan and a
checklist, so a person can decide. Nothing here places, queues or paper-trades an order.

Rebuilt from public descriptions only (order-block.com's disclosures page and stoclio.in's methodology, board and
X-Ray pages, read 16-17 Dec 2026). No code, data or paid content from either site is used.

Two rankings, kept apart because they answer different questions:

* Movers score (the Liquidity Board, as order-block.com publishes it): today's move from the open divided by the
  stock's average daily range over about the last 50 calendar days, counted only when the move is clean (the
  distance on one side of the open more than twice the other side), else zero. ``order_blocks.strength``.
* Setup rank (the Setups list, the shape Stoclio describes): movers score x (0.55 + 0.45 x closeness to the
  nearest waiting order block on the same side), with a visible checklist instead of a fitted probability.

What it can't do: our backtests on 14 years of Nifty 200 stocks found no order block rule that beat random price
levels by more than luck, and none came close to holding the Nifty 200 (+11.9% a year). The best variant (a
liquidity sweep and a price gap inside the move, 10-day exit) made about +2% a year against +1.3% on random
levels, the best of 30 tries. The checklist marks that variant so it can be watched, not trusted.

Data: daily NSE bars always; today's live open/high/low/last, futures open interest and option chains only with
the owner's Kite login on this server; 5-minute charts from Yahoo (free, delayed). Missing data shows as missing.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.alphadesk import order_blocks as OB

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
FALLBACK_UNIVERSE = "nifty200"
NEAR_ATR = 0.5  # Stoclio's "near an order block" filter
CLOSE_FADE_ATR = 3.0  # closeness falls from 1 at the block edge to 0 at 3 ATR away
STRONG_BREAK_ATR = 2.5
SWEEP_LOOKBACK = 20  # same as the 17 Dec filter study
TARGETS_R = (1.0, 2.0, 3.0)
BOARD_SIZE = 20
SETUPS_SIZE = 25
TTL_S = 60.0  # the board refreshes once a minute, like order-block.com's
INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX"}

CANNOT_PREDICT = [
    "Our 14-year backtest on Nifty 200 stocks found no order block rule that beat random price levels by more "
    "than luck, and none came close to holding the Nifty 200 (+11.9% a year).",
    "The best of 30 versions (a liquidity sweep and a price gap in the move, sold after 10 days) made about +2% a "
    "year against +1.3% on random levels. That is likely luck, so the checklist marks it but the rank doesn't lean "
    "on it.",
    "Rank orders today's stocks by how cleanly they moved and how close they sit to a waiting block. It says where "
    "to look, not what will happen.",
    "Bullish setups are listed calmest first (22 Dec 2026 test, 148,386 past setups): the biggest clean up-moves did "
    "worse than average the next week. Even the calmest-first top 5 lost about 0.1% over 5 days after costs.",
]
# Bullish Setups order (scripts/ob_rank_study.py, 22 Dec 2026): equal-weight percentile ranks among today's bullish
# setups, chosen on 2013-2019 and checked on 2020-2026. True = higher is better.
BULL_ORDER = (("atr_pct", False), ("rel_volume", False), ("score", False), ("from_52w_high_pct", True), ("block_age", True))


# --- small indicators on daily bars --------------------------------------------------------------------------


def rsi(c: np.ndarray, n: int = 14) -> float | None:
    """Wilder's RSI of the last value."""
    c = np.asarray(c, dtype=float)
    c = c[np.isfinite(c)]
    if len(c) <= n:
        return None
    d = np.diff(c)
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    au, ad = up[:n].mean(), dn[:n].mean()
    for u, w in zip(up[n:], dn[n:]):
        au, ad = (au * (n - 1) + u) / n, (ad * (n - 1) + w) / n
    if ad == 0:
        return 100.0
    return round(100 - 100 / (1 + au / ad), 1)


def efficiency_ratio(c: np.ndarray, n: int = 10) -> float | None:
    """Kaufman's efficiency ratio: net move over the path travelled, 0 (noise) to 1 (straight line)."""
    c = np.asarray(c, dtype=float)
    if len(c) <= n or not np.isfinite(c[-n - 1:]).all():
        return None
    path = np.abs(np.diff(c[-n - 1:])).sum()
    return round(abs(c[-1] - c[-n - 1]) / path, 2) if path > 0 else None


def swing_points(h: np.ndarray, lo: np.ndarray, swing: int = OB.SWING) -> tuple[list[int], list[int]]:
    """Indexes of swing highs and swing lows (no higher high / lower low ``swing`` bars either side)."""
    n = len(h)
    highs, lows = [], []
    for k in range(swing, n - swing):
        wh, wl = h[k - swing:k + swing + 1], lo[k - swing:k + swing + 1]
        if np.isfinite(wh).all() and h[k] == wh.max() and h[k] > h[k - swing:k].max():
            highs.append(k)
        if np.isfinite(wl).all() and lo[k] == wl.min() and lo[k] < lo[k - swing:k].min():
            lows.append(k)
    return highs, lows


def liquidity_levels(h: np.ndarray, lo: np.ndarray, last: float, window: int = 120) -> dict[str, list[dict[str, Any]]]:
    """Swing highs above the price and swing lows below it that no later bar has traded through: the places
    stops tend to sit ("liquidity"). Nearest first."""
    n = len(h)
    sh, sl = swing_points(h, lo)
    start = max(0, n - window)
    above, below = [], []
    for k in sh:
        if k >= start and h[k] > last and (k + 1 >= n or np.nanmax(h[k + 1:]) <= h[k]):
            above.append({"i": k, "price": float(h[k])})
    for k in sl:
        if k >= start and lo[k] < last and (k + 1 >= n or np.nanmin(lo[k + 1:]) >= lo[k]):
            below.append({"i": k, "price": float(lo[k])})
    above.sort(key=lambda x: x["price"])
    below.sort(key=lambda x: -x["price"])
    return {"above": above, "below": below}


def fair_value_gaps(h: np.ndarray, lo: np.ndarray, window: int = 60) -> list[dict[str, Any]]:
    """Three-bar price gaps in the last ``window`` bars that later prices haven't filled.
    Bullish: a bar's low above the high two bars earlier. Bearish: a bar's high below the low two bars earlier."""
    n = len(h)
    out = []
    for k in range(max(2, n - window), n):
        if lo[k] > h[k - 2]:
            top, bottom = float(lo[k]), float(h[k - 2])
            filled = k + 1 < n and np.nanmin(lo[k + 1:]) <= bottom
            if not filled:
                out.append({"side": "LONG", "i": k, "top": top, "bottom": bottom})
        elif h[k] < lo[k - 2]:
            top, bottom = float(lo[k - 2]), float(h[k])
            filled = k + 1 < n and np.nanmax(h[k + 1:]) >= top
            if not filled:
                out.append({"side": "SHORT", "i": k, "top": top, "bottom": bottom})
    return out


def swept(h: np.ndarray, lo: np.ndarray, b: OB.Block) -> bool:
    """The move into the block took out the extreme of the 20 sessions before the block candle (the 17 Dec filter
    study's "sweep", mirrored for bearish blocks)."""
    j, i = b.candle, b.formed
    if b.side == "LONG":
        prior = lo[max(j - SWEEP_LOOKBACK, 0):j]
        return len(prior) >= SWEEP_LOOKBACK // 2 and np.isfinite(prior).all() and np.nanmin(lo[j:i + 1]) < prior.min()
    prior = h[max(j - SWEEP_LOOKBACK, 0):j]
    return len(prior) >= SWEEP_LOOKBACK // 2 and np.isfinite(prior).all() and np.nanmax(h[j:i + 1]) > prior.max()


def gapped(h: np.ndarray, lo: np.ndarray, b: OB.Block) -> bool:
    """The leg from the block candle to the break holds a price gap in the break's direction (the study's "gap")."""
    j, i = b.candle, b.formed
    ks = range(max(j + 2, 2), i + 1)
    if b.side == "LONG":
        return any(lo[k] > h[k - 2] for k in ks if np.isfinite(lo[k]) and np.isfinite(h[k - 2]))
    return any(h[k] < lo[k - 2] for k in ks if np.isfinite(h[k]) and np.isfinite(lo[k - 2]))


def plan(b: OB.Block, atr_formed: float, liquidity: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, Any] | None:
    """Entry at the block edge, stop past the far edge plus 0.2 ATR, targets at 1R, 2R and 3R, and the nearest
    untouched swing level in the trade's direction as a liquidity target. None when the risk is outside 0.15-4 ATR."""
    lv = OB.levels(b, atr_formed, 1.0)
    if lv is None:
        return None
    sgn = 1 if b.side == "LONG" else -1
    entry, stop, risk = lv["entry"], lv["stop"], lv["risk"]
    out: dict[str, Any] = {"side": b.side, "entry": round(entry, 2), "stop": round(stop, 2), "risk": round(risk, 2),
                           "risk_pct": round(risk / entry * 100, 2) if entry else None}
    for k, r in enumerate(TARGETS_R, start=1):
        out[f"tp{k}"] = round(entry + sgn * r * risk, 2)
    out["liquidity_target"] = None
    if liquidity:
        side = liquidity["above" if sgn > 0 else "below"]
        beyond = [x for x in side if (x["price"] - entry) * sgn > 0]
        if beyond:
            px = beyond[0]["price"]
            out["liquidity_target"] = {"price": round(px, 2), "r": round((px - entry) * sgn / risk, 2)}
    return out


def oi_label(price_chg: float | None, oi_chg: float | None) -> str | None:
    """Standard futures open interest reading."""
    if price_chg is None or oi_chg is None or price_chg == 0 or oi_chg == 0:
        return None
    if price_chg > 0:
        return "long_buildup" if oi_chg > 0 else "short_covering"
    return "short_buildup" if oi_chg > 0 else "long_unwinding"


def oi_agrees(side: str | None, label: str | None) -> bool | None:
    if side is None or label is None:
        return None
    if side == "LONG":
        return label in {"long_buildup", "short_covering"}
    return label in {"short_buildup", "long_unwinding"}


# --- one stock ------------------------------------------------------------------------------------------------


def xray_row(symbol: str, df: pd.DataFrame, quote: dict[str, Any] | None = None, *,
             index_up: bool | None = None, index_ret20: float | None = None,
             oi: dict[str, Any] | None = None, flags: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Everything the X-Ray shows for one stock.

    ``df`` holds completed daily bars (open, high, low, close, volume). ``quote`` (open, high, low, last, volume)
    is today's live session; without it the last completed bar stands in (an end-of-day view)."""
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) < 60:
        return None
    if quote and all(quote.get(k) for k in ("open", "high", "low", "last")):
        o_, h_, l_, last = (float(quote[k]) for k in ("open", "high", "low", "last"))
        vol = float(quote.get("volume") or 0) or None
        hist = df
        as_of = str(quote.get("time") or "live")
        live = True
    else:
        bar = df.iloc[-1]
        o_, h_, l_, last = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        vol = float(bar.get("volume") or 0) or None
        hist = df.iloc[:-1]
        as_of = str(df.index[-1])[:10]
        live = False
    prev_close = float(hist["close"].iloc[-1])
    avg = OB.avg_range_pct(hist)
    score = OB.strength(o_, h_, l_, last, avg)
    side = "LONG" if score > 0 else "SHORT" if score < 0 else None

    # indicators on the completed bars plus today
    closes = np.append(hist["close"].to_numpy(dtype=float), last)
    highs = np.append(hist["high"].to_numpy(dtype=float), h_)
    lows = np.append(hist["low"].to_numpy(dtype=float), l_)
    # Blocks come from every completed bar (in the end-of-day view that includes the last session, so a block
    # that formed today shows up); today's live bar is never used to form one.
    base = df
    a_base = OB.atr(base["high"].to_numpy(dtype=float), base["low"].to_numpy(dtype=float), base["close"].to_numpy(dtype=float))
    atr_now = float(a_base[-1]) if len(a_base) and np.isfinite(a_base[-1]) else None
    sma50 = float(closes[-50:].mean()) if len(closes) >= 50 else None
    sma200 = float(closes[-200:].mean()) if len(closes) >= 200 else None
    trend = None if sma200 is None else ("up" if last > sma200 else "down")
    vols = hist["volume"].to_numpy(dtype=float) if "volume" in hist else np.array([])
    vavg = float(np.nanmean(vols[-20:])) if len(vols) >= 20 and np.nanmean(vols[-20:]) > 0 else None
    ret20 = float(closes[-1] / closes[-21] - 1) if len(closes) > 21 and closes[-21] > 0 else None
    hi52 = float(np.nanmax(highs[-250:]))

    row: dict[str, Any] = {
        "symbol": symbol, "as_of": as_of, "live": live, "last": round(last, 2), "open": round(o_, 2),
        "high": round(h_, 2), "low": round(l_, 2), "prev_close": round(prev_close, 2),
        "change_pct": round((last / prev_close - 1) * 100, 2) if prev_close else None,
        "from_open_pct": round((last / o_ - 1) * 100, 2) if o_ else None,
        "gap_pct": round((o_ / prev_close - 1) * 100, 2) if prev_close else None,
        "score": score, "avg_range_pct": None if avg is None else round(avg, 2), "bias": side,
        "rsi": rsi(closes), "efficiency": efficiency_ratio(closes),
        "rel_volume": round(vol / vavg, 2) if vol and vavg else None,
        "atr_pct": round(atr_now / last * 100, 2) if atr_now and last else None,
        "trend": trend, "above_sma50": None if sma50 is None else last > sma50,
        "rs_vs_nifty_pct": round((ret20 - index_ret20) * 100, 2) if ret20 is not None and index_ret20 is not None else None,
        "from_52w_high_pct": round((last / hi52 - 1) * 100, 2) if hi52 > 0 else None,
        "oi": oi, "flags": flags or {},
        "block": None, "support_block": None, "resistance_block": None, "plan": None, "checks": {},
        "conviction": None, "rank": 0.0, "proximity": None, "event": None,
    }

    # waiting order blocks (formed in the last 10 sessions, order not yet filled, not broken)
    h_arr, l_arr = base["high"].to_numpy(dtype=float), base["low"].to_numpy(dtype=float)
    waiting = OB.pending(base)
    liq = liquidity_levels(highs, lows, last)
    row["support"] = round(liq["below"][0]["price"], 2) if liq["below"] else None
    row["resistance"] = round(liq["above"][0]["price"], 2) if liq["above"] else None

    def describe(b: OB.Block, _a_formed: float) -> dict[str, Any]:
        dist = abs(last - b.edge) / atr_now if atr_now else None
        inside = b.bottom <= last <= b.top
        return {"side": b.side, "top": round(b.top, 2), "bottom": round(b.bottom, 2),
                "candle": str(base.index[b.candle])[:10], "formed": str(base.index[b.formed])[:10],
                "impulse_atr": b.impulse_atr, "distance_atr": None if dist is None else round(0.0 if inside else dist, 2),
                "inside": inside, "sweep": swept(h_arr, l_arr, b), "gap": gapped(h_arr, l_arr, b),
                "age": len(base) - 1 - b.formed}

    by_side: dict[str, tuple[OB.Block, float] | None] = {"LONG": None, "SHORT": None}
    for s in ("LONG", "SHORT"):
        cands = [(b, a) for b, a, _ in waiting if b.side == s]
        if cands:
            by_side[s] = min(cands, key=lambda x: abs(last - x[0].edge))
    if by_side["LONG"]:
        row["support_block"] = describe(*by_side["LONG"])
    if by_side["SHORT"]:
        row["resistance_block"] = describe(*by_side["SHORT"])

    # latest event: the newest block formation or today's sweep of a swing level
    blocks_all = OB.find_blocks(base["open"].to_numpy(dtype=float), h_arr, l_arr, base["close"].to_numpy(dtype=float))
    if blocks_all:
        lb = blocks_all[-1]
        row["event"] = {"kind": "bullish_block" if lb.side == "LONG" else "bearish_block",
                        "date": str(base.index[lb.formed])[:10]}
    hh, hl = hist["high"].to_numpy(dtype=float), hist["low"].to_numpy(dtype=float)
    sh, sl = swing_points(hh, hl)
    if sl and l_ < hl[sl[-1]] < last:
        row["event"] = {"kind": "swept_low", "date": as_of[:10], "level": round(float(hl[sl[-1]]), 2)}
    elif sh and h_ > hh[sh[-1]] > last:
        row["event"] = {"kind": "swept_high", "date": as_of[:10], "level": round(float(hh[sh[-1]]), 2)}

    # the active block: same side as today's clean move; when the day is choppy, the nearest of the two
    pick_side = side
    if pick_side is None:
        near = [(s, v) for s, v in by_side.items() if v]
        if near:
            pick_side = min(near, key=lambda x: abs(last - x[1][0].edge))[0]
    chosen = by_side.get(pick_side) if pick_side else None
    if chosen is None:
        return row
    b, a_formed = chosen
    blk = describe(b, a_formed)
    p = plan(b, a_formed, liq)
    if p is None:
        return row
    row["block"], row["plan"] = blk, p
    dist = blk["distance_atr"]
    proximity = None if dist is None else max(0.0, 1.0 - dist / CLOSE_FADE_ATR)
    row["proximity"] = None if proximity is None else round(proximity, 2)
    if side is not None and proximity is not None:
        row["rank"] = round(abs(score) * (0.55 + 0.45 * proximity), 3)
    aligned = None if trend is None else (trend == "up") == (b.side == "LONG")
    checks = {
        "clean_move": side == b.side and abs(score) >= 1.0,
        "trend_aligned": aligned,
        "index_aligned": None if index_up is None else index_up == (b.side == "LONG"),
        "near_block": None if dist is None else dist <= NEAR_ATR,
        "strong_break": b.impulse_atr >= STRONG_BREAK_ATR,
        "sweep_and_gap": blk["sweep"] and blk["gap"],
        "oi_confirms": oi_agrees(b.side, (oi or {}).get("label")),
        "not_in_ban": None if (flags or {}).get("ban") is None else not flags["ban"],
    }
    row["checks"] = checks
    known = [v for v in checks.values() if v is not None]
    row["conviction"] = int(round(100 * sum(known) / len(known))) if known else None
    return row


# --- market context -------------------------------------------------------------------------------------------

_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()


def _cached(key: str, fn: Callable[[], Any], ttl: float) -> Any:
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _LOCK:
        _CACHE[key] = (now, val)
    return val


def _yahoo_closes(ticker: str) -> list[dict[str, Any]]:
    from backtest.loaders import yahoo_client

    return [b for b in yahoo_client.get_chart(ticker, interval="1d", range_="2y") if b.get("close")]


def index_tile(name: str, ticker: str, loader: Callable[[str], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    try:
        bars = (loader or _yahoo_closes)(ticker)
    except Exception as exc:  # noqa: BLE001
        logger.info("index %s unavailable: %s", ticker, exc)
        bars = []
    closes = [float(b["close"]) for b in bars]
    if len(closes) < 2:
        return {"name": name, "available": False}
    last, prev = closes[-1], closes[-2]
    sma200 = sum(closes[-200:]) / 200 if len(closes) >= 200 else None
    return {"name": name, "available": True, "last": round(last, 2), "change_pct": round((last / prev - 1) * 100, 2),
            "above_200dma": None if sma200 is None else last > sma200,
            "ret20_pct": round((closes[-1] / closes[-21] - 1) * 100, 2) if len(closes) > 21 else None}


def vix_note(v: dict[str, Any]) -> str | None:
    if not v.get("available"):
        return None
    lvl, chg = v["last"], v["change_pct"]
    if lvl >= 24:
        return "Volatility is high (India VIX 24 or more): moves can overshoot blocks."
    if lvl >= 18 and chg >= 8:
        return "Volatility is rising fast: expect wider swings than usual."
    return None


def ban_list(fetch: Callable[[], str] | None = None) -> list[str] | None:
    """Today's F&O ban list from NSE's public archive, or None when it can't be read."""
    def get() -> list[str] | None:
        try:
            if fetch is not None:
                text = fetch()
            else:
                import requests

                r = requests.get("https://nsearchives.nseindia.com/content/fo/fo_secban.csv", timeout=8,
                                 headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"})
                if r.status_code != 200:
                    return None
                text = r.text
        except Exception as exc:  # noqa: BLE001
            logger.info("ban list unavailable: %s", exc)
            return None
        out = []
        for line in text.splitlines()[1:]:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[1]:
                out.append(parts[1].upper())
        return out

    return get() if fetch is not None else _cached("ban", get, 3600)


# --- F&O list and futures open interest (Kite only) -----------------------------------------------------------


def _nfo() -> dict[str, dict[str, Any]]:
    try:
        from src.alphadesk import wealth

        return wealth._nfo_instruments()
    except Exception as exc:  # noqa: BLE001
        logger.info("NFO instruments unavailable: %s", exc)
        return {}


def near_futures(instruments: dict[str, dict[str, Any]], today: date | None = None) -> dict[str, str]:
    """{stock: tradingsymbol of its nearest unexpired future}, indices left out."""
    today = today or datetime.now(IST).date()
    best: dict[str, tuple[str, str]] = {}
    for ts, r in instruments.items():
        if r.get("instrument_type") != "FUT":
            continue
        name = str(r.get("name") or "").upper()
        exp = str(r.get("expiry") or "")[:10]
        if not name or name in INDEX_NAMES or not exp or exp < today.isoformat():
            continue
        if name not in best or exp < best[name][0]:
            best[name] = (exp, ts)
    return {k: v[1] for k, v in best.items()}


def fno_universe() -> list[str] | None:
    futs = near_futures(_nfo())
    return sorted(futs) if futs else None


def _oi_file():
    from src.config.paths import get_runtime_root

    return get_runtime_root() / "data" / "orderblock_oi.json"


def futures_oi(symbols: list[str], *, quote_fn: Callable[[list[str]], dict] | None = None,
               instruments: dict[str, dict[str, Any]] | None = None, store=None,
               today: date | None = None) -> dict[str, dict[str, Any]]:
    """Near-month futures price change, open interest and its change since the last session we saw.

    Kite's quote has today's OI but not yesterday's, so the first reading of each day is kept on disk and compared
    with the latest earlier day. The first day after this ships shows OI without a change."""
    today = today or datetime.now(IST).date()
    if quote_fn is None:
        try:
            from src.alphadesk import wealth

            kite = wealth.kite_client()
        except Exception:  # noqa: BLE001
            kite = None
        if kite is None:
            return {}
        quote_fn = kite.quote
    futs = near_futures(instruments if instruments is not None else _nfo(), today)
    keys = {s: f"NFO:{futs[s]}" for s in symbols if s in futs}
    if not keys:
        return {}
    data: dict[str, Any] = {}
    vals = list(keys.values())
    for i in range(0, len(vals), 450):
        try:
            data.update(quote_fn(vals[i:i + 450]) or {})
        except Exception as exc:  # noqa: BLE001
            logger.info("futures quotes failed: %s", exc)
    path = store if store is not None else _oi_file()
    try:
        hist = json.loads(path.read_text()) if path.exists() else {}
    except Exception:  # noqa: BLE001
        hist = {}
    earlier = sorted(d for d in hist if d < today.isoformat())
    prev = hist.get(earlier[-1], {}) if earlier else {}
    todays = hist.get(today.isoformat(), {})
    out: dict[str, dict[str, Any]] = {}
    for s, k in keys.items():
        q = data.get(k) or {}
        oi_now = q.get("oi")
        ltp = q.get("last_price")
        pclose = (q.get("ohlc") or {}).get("close")
        if oi_now is None or not ltp:
            continue
        todays[s] = oi_now
        pchg = (float(ltp) / float(pclose) - 1) * 100 if pclose else None
        oprev = prev.get(s)
        ochg = (float(oi_now) / float(oprev) - 1) * 100 if oprev else None
        out[s] = {"future": futs[s], "oi": int(oi_now), "price_change_pct": None if pchg is None else round(pchg, 2),
                  "oi_change_pct": None if ochg is None else round(ochg, 2), "label": oi_label(pchg, ochg)}
    if todays:
        hist[today.isoformat()] = todays
        for d in sorted(hist)[:-5]:
            hist.pop(d, None)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(hist))
        except Exception as exc:  # noqa: BLE001
            logger.info("could not keep OI history: %s", exc)
    return out


# --- the board service ----------------------------------------------------------------------------------------


def _live_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    try:
        from src.live.profit_guard.feeds import live_quotes

        if live_quotes.active() and live_quotes.session_has_started():
            live_quotes.prime(symbols)
            for s in symbols:
                q = live_quotes.quote(s)
                tb = live_quotes.today_bar(q) if q else None
                if tb:
                    out[s] = {"open": tb["open"], "high": tb["high"], "low": tb["low"], "last": tb["close"],
                              "volume": tb.get("volume")}
    except Exception as exc:  # noqa: BLE001
        logger.info("no live quotes: %s", exc)
    return out


def desk(universe: str = "fno", *, loader=None, quotes=None, market=None, oi=None, bans=None,
         now: float | None = None) -> dict[str, Any]:
    """The whole page in one payload: market tiles, Liquidity Board, Setups and the X-Ray rows."""
    t_now = now if now is not None else time.time()
    real = loader is None and quotes is None
    key = f"desk:{universe}"
    if real:
        with _LOCK:
            hit = _CACHE.get(key)
        if hit and t_now - hit[0] < TTL_S:
            return hit[1]

    used = universe
    if universe == "fno":
        syms = fno_universe() if real else None
        if not syms:
            used = FALLBACK_UNIVERSE
    if used != "fno":
        from src.alphadesk.index_lists import members

        syms = [m["symbol"] for m in members(used)]
    if loader is None:
        from src.alphadesk.strategies import load_bars as loader  # noqa: N813
    bars = loader(syms, 2)

    if market is None:
        market = {"nifty": index_tile("Nifty 50", "^NSEI"), "banknifty": index_tile("Bank Nifty", "^NSEBANK"),
                  "vix": index_tile("India VIX", "^INDIAVIX")}
    nifty = market.get("nifty") or {}
    idx_up = nifty.get("above_200dma")
    idx_ret = nifty.get("ret20_pct")
    idx_ret = None if idx_ret is None else idx_ret / 100

    q_today = _live_quotes(syms) if quotes is None else quotes
    oi_map = (futures_oi(syms) if real else {}) if oi is None else oi
    bans_list = (ban_list() if real else None) if bans is None else bans
    ban_set = set(bans_list or [])
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    rows = []
    for s, df in bars.items():
        q = q_today.get(s)
        if q is not None and len(df) and pd.Timestamp(df.index[-1]).date() >= today:
            df = df.iloc[:-1]
        flags = {"ban": (s in ban_set) if bans_list is not None else None}
        try:
            r = xray_row(s, df, q, index_up=idx_up, index_ret20=idx_ret, oi=oi_map.get(s), flags=flags)
        except Exception as exc:  # noqa: BLE001 - one bad series must not sink the page
            logger.info("x-ray row failed for %s: %s", s, exc)
            r = None
        if r:
            rows.append(r)

    bull = sorted((r for r in rows if r["score"] > 0), key=lambda r: -r["score"])[:BOARD_SIZE]
    bear = sorted((r for r in rows if r["score"] < 0), key=lambda r: r["score"])[:BOARD_SIZE]
    setups = setups_list(rows)
    counts = {"bullish": sum(r["score"] > 0 for r in rows), "bearish": sum(r["score"] < 0 for r in rows),
              "choppy": sum(r["score"] == 0 for r in rows), "with_block": sum(bool(r["plan"]) for r in rows)}
    rows.sort(key=lambda r: (-r["rank"], r["block"]["distance_atr"] if r["block"] and r["block"]["distance_atr"] is not None else 99))
    source = "kite" if q_today else "nse_eod"
    out = {
        "universe": used, "asked": universe, "source": source, "stocks": len(rows),
        "as_of": max((r["as_of"] for r in rows), default=None),
        "market": {**market, "index_up": idx_up, "vix_note": vix_note(market.get("vix") or {}),
                   "ban_list": bans_list, "counts": counts},
        "data": {"live_prices": bool(q_today), "open_interest": bool(oi_map), "ban_list": bans_list is not None,
                 "results_calendar": False},
        "bullish": bull, "bearish": bear, "setups": setups, "rows": rows,
        "cannot_predict": CANNOT_PREDICT,
        "disclaimer": "Suggestions to look at, not advice. Nothing here places an order.",
    }
    if real:
        with _LOCK:
            _CACHE[key] = (t_now, out)
    return out


def bull_order(rows: list[dict[str, Any]]) -> None:
    """Set ``setup_order`` (0-100, higher first) on today's bullish setups: calmer stock, normal volume, smaller
    move today, nearer the 52-week high, older waiting block. A missing value counts as the middle."""
    bulls = [r for r in rows if r["rank"] > 0 and r["plan"] and r["bias"] == "LONG"]
    if not bulls:
        return
    total = np.zeros(len(bulls))
    for key, higher_better in BULL_ORDER:
        vals = pd.Series([(r["block"] or {}).get("age") if key == "block_age" else r.get(key) for r in bulls], dtype=float)
        pr = vals.rank(pct=True, ascending=higher_better).fillna(0.5)
        total += pr.to_numpy()
    for r, v in zip(bulls, total / len(BULL_ORDER)):
        r["setup_order"] = round(float(v) * 100, 1)


def setups_list(rows: list[dict[str, Any]], size: int = SETUPS_SIZE) -> list[dict[str, Any]]:
    """Top setups by rank, with the bullish places filled calmest first (``bull_order``). Bearish setups, and how
    many places each side gets, stay as the rank puts them."""
    cands = [r for r in rows if r["rank"] > 0 and r["plan"]]
    bull_order(cands)
    top = sorted(cands, key=lambda r: -r["rank"])[:size]
    bulls = sorted((r for r in cands if r["bias"] == "LONG"), key=lambda r: -r.get("setup_order", 0))
    it = iter(bulls)
    return [next(it) if r["bias"] == "LONG" else r for r in top]


# --- charts ---------------------------------------------------------------------------------------------------


def _block_status(b: OB.Block, o, h, lo, c, a) -> tuple[str, int | None]:
    """waiting (formed in the last 10 sessions, price not back yet), untested (older, price never came back), tested
    (price came back into the zone) or broken (closed through the far edge); and the bar it ended."""
    sgn = 1 if b.side == "LONG" else -1
    lv = OB.levels(b, a[b.formed], 1.0)
    stop = lv["stop"] if lv else b.far
    for t in range(b.formed + 1, len(c)):
        if (c[t] - b.far) * sgn < 0:
            return "broken", t
        if OB.fill(b, o[t], h[t], lo[t], stop) is not None:
            return "tested", t
    return ("waiting" if len(c) - 1 - b.formed <= OB.PENDING_BARS else "untested"), None


def chart_payload(symbol: str, df: pd.DataFrame, *, interval: str = "1d", keep: int = 260,
                  quote: dict[str, Any] | None = None) -> dict[str, Any]:
    """Candles, order block zones, liquidity levels, price gaps and today's plan for one stock."""
    df = df.dropna(subset=["open", "high", "low", "close"])
    o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    a = OB.atr(h, lo, c)
    n = len(c)
    start = max(0, n - keep)

    def t(i: int) -> Any:
        ts = pd.Timestamp(df.index[i])
        if interval == "1d":
            return ts.strftime("%Y-%m-%d")
        # lightweight-charts takes seconds; bars are naive IST, shown as wall-clock time
        return int(ts.replace(tzinfo=timezone.utc).timestamp())

    candles = [{"time": t(i), "open": round(o[i], 2), "high": round(h[i], 2), "low": round(lo[i], 2),
                "close": round(c[i], 2), "volume": float(df["volume"].iloc[i]) if "volume" in df else None}
               for i in range(start, n)]
    blocks = []
    for b in OB.find_blocks(o, h, lo, c, a):
        if b.formed < start:
            continue
        status, end = _block_status(b, o, h, lo, c, a)
        blocks.append({"side": b.side, "top": round(b.top, 2), "bottom": round(b.bottom, 2), "from": t(b.candle),
                       "formed": t(b.formed), "to": t(end) if end is not None else t(n - 1), "status": status,
                       "impulse_atr": b.impulse_atr, "sweep": swept(h, lo, b), "gap": gapped(h, lo, b)})
    liq = liquidity_levels(h, lo, float(c[-1]), window=min(keep, 120))
    levels = ([{"side": "above", "price": round(x["price"], 2), "from": t(x["i"])} for x in liq["above"][:4]]
              + [{"side": "below", "price": round(x["price"], 2), "from": t(x["i"])} for x in liq["below"][:4]])
    gaps = [{"side": g["side"], "top": round(g["top"], 2), "bottom": round(g["bottom"], 2), "from": t(g["i"])}
            for g in fair_value_gaps(h, lo, window=min(keep, 60))]
    sma = {}
    for w in (50, 200) if interval == "1d" else (20,):
        s = pd.Series(c).rolling(w).mean().to_numpy()
        sma[str(w)] = [{"time": t(i), "value": round(float(s[i]), 2)} for i in range(start, n) if np.isfinite(s[i])]
    out = {"symbol": symbol, "interval": interval, "candles": candles, "blocks": blocks[-30:], "liquidity": levels,
           "gaps": gaps[-12:], "sma": sma, "row": None}
    if interval == "1d" and n >= 60:
        # the X-Ray row on completed bars (+ the live session when there is one)
        out["row"] = xray_row(symbol, df, quote)
    return out


def chart(symbol: str, interval: str = "1d") -> dict[str, Any]:
    sym = symbol.upper().strip().replace(".NS", "")
    if interval == "5m":
        from src.alphadesk.intraday import bars as ibars

        _ticker, frame = ibars.fetch(sym, "5d", "5m", ttl=60)
        if frame is None or frame.empty:
            return {"symbol": sym, "interval": interval, "available": False,
                    "reason": "No 5-minute bars came back for this stock."}
        out = chart_payload(sym, frame, interval="5m", keep=375)
        out.update({"available": True, "source": "yahoo", "note": "5-minute bars from Yahoo, free and delayed."})
        return out
    from src.alphadesk.strategies import load_bars

    df = load_bars([sym], 2).get(sym)
    if df is None or df.empty:
        return {"symbol": sym, "interval": interval, "available": False, "reason": "No daily bars for this stock."}
    q = _live_quotes([sym]).get(sym)
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    if q is not None and pd.Timestamp(df.index[-1]).date() >= today:
        df = df.iloc[:-1]
    out = chart_payload(sym, df, interval="1d", quote=q)
    if q is not None and out["candles"]:
        out["candles"].append({"time": today.isoformat(), "open": q["open"], "high": q["high"], "low": q["low"],
                               "close": q["last"], "volume": q.get("volume")})
    out.update({"available": True, "source": "kite" if q else "nse_eod"})
    return out


def options(symbol: str) -> dict[str, Any]:
    """Option walls (the strikes with the most open interest) and PCR for one stock. Kite login needed."""
    from src.alphadesk import wealth

    ch = wealth.option_chain(symbol.upper().strip())
    if not ch.get("available"):
        return ch
    rows = ch["rows"]
    spot = ch.get("spot") or 0
    ce = [(r["strike"], (r.get("ce") or {}).get("oi") or 0) for r in rows if r["strike"] >= spot]
    pe = [(r["strike"], (r.get("pe") or {}).get("oi") or 0) for r in rows if r["strike"] <= spot]
    call_wall = max(ce, key=lambda x: x[1])[0] if ce and max(x[1] for x in ce) > 0 else None
    put_wall = max(pe, key=lambda x: x[1])[0] if pe and max(x[1] for x in pe) > 0 else None
    return {"available": True, "symbol": ch["underlying"], "expiry": ch["expiry"], "spot": spot, "pcr": ch.get("pcr"),
            "max_pain": ch.get("max_pain"), "call_wall": call_wall, "put_wall": put_wall}

"""Order blocks on daily bars: the detector, three trade profiles and the liquidity board.

Rebuilt from public descriptions only (order-block.com's disclosures page and stoclio.in's methodology page,
read 16 Dec 2026). No code, data or paid content from either site is used.

* Order block: the last opposite candle before a move that breaks the most recent swing high (bullish) or swing
  low (bearish). The zone runs from that candle's body edge to its wick (bullish: open to low; bearish: open to
  high). A swing high/low is a bar with no higher high (lower low) two bars either side, so it is only known two
  bars later. Nothing here looks ahead.
* Trade plan: a limit order at the zone edge, stop past the far edge plus 0.2 ATR, skipped if the risk is under
  0.15 ATR or over 4 ATR. The three profiles share that entry and stop and differ only in the payoff:
  low risk takes 1.5R, medium moves the stop to entry at 1R and takes 2.5R, high trails 1.5 ATR and takes 4R.
  They map one-to-one onto the paper ledger's exit plans (fixed, breakeven, trail), so paper = backtest.
* Liquidity board: today's move from the open divided by the stock's average daily range over about the last
  50 calendar days, counted only when the move is clean (the distance on one side of the open more than twice
  the other side); otherwise zero ("choppy"). Strongest first, top 20 each side.

Paper only. Nothing here places orders.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

SWING = 2  # bars either side of a swing point
MIN_IMPULSE_ATR = 1.5  # the break must carry price this many ATRs past the block's far edge
LOOKBACK = 10  # bars before the move's extreme in which to look for the opposite candle
PENDING_BARS = 10  # a limit order at the block waits this many sessions after the break
STOP_PAD_ATR = 0.2
MIN_RISK_ATR, MAX_RISK_ATR = 0.15, 4.0
RANGE_SESSIONS = 34  # completed sessions in about 50 calendar days
CLEAN_RATIO = 2.0
BOARD_SIZE = 20

PROFILES: dict[str, dict[str, Any]] = {
    "ob_low": {"name": "Order block, low risk (1:1.5)", "risk": "low", "target_r": 1.5, "plan": "fixed",
               "how": "Take the whole position off at 1.5R. Stop stays where it started."},
    "ob_medium": {"name": "Order block, medium risk (1:2.5)", "risk": "medium", "target_r": 2.5, "plan": "breakeven",
                  "how": "Move the stop to the entry once price is 1R in profit; take profit at 2.5R."},
    "ob_high": {"name": "Order block, high risk (1:4)", "risk": "high", "target_r": 4.0, "plan": "trail",
                "how": "Trail the stop 1.5 ATR behind the best price; take profit at 4R."},
}


@dataclass(frozen=True)
class Block:
    side: str  # LONG (bullish block, buy the retest) or SHORT
    formed: int  # bar index of the close that broke structure (the block is known from this close)
    candle: int  # bar index of the order block candle
    top: float
    bottom: float
    impulse_atr: float

    @property
    def edge(self) -> float:
        """Where the limit order sits: the near edge of the zone."""
        return self.top if self.side == "LONG" else self.bottom

    @property
    def far(self) -> float:
        return self.bottom if self.side == "LONG" else self.top


def atr(h: np.ndarray, lo: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    pc = np.concatenate([[np.nan], c[:-1]])
    tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
    return pd.Series(tr).rolling(n, min_periods=n).mean().to_numpy()


def find_blocks(o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray, a: np.ndarray | None = None,
                *, swing: int = SWING, min_impulse: float = MIN_IMPULSE_ATR, lookback: int = LOOKBACK) -> list[Block]:
    """Every order block in the series, in the order they became known."""
    o, h, lo, c = (np.asarray(x, dtype=float) for x in (o, h, lo, c))
    a = atr(h, lo, c) if a is None else np.asarray(a, dtype=float)
    n = len(c)
    out: list[Block] = []
    sh = sl = None  # (level, index) of the latest unbroken swing high / low
    for i in range(2 * swing, n):
        k = i - swing
        win_h, win_l = h[k - swing:k + swing + 1], lo[k - swing:k + swing + 1]
        if np.all(np.isfinite(win_h)) and h[k] == win_h.max() and h[k] > h[k - swing:k].max():
            sh = (h[k], k)
        if np.all(np.isfinite(win_l)) and lo[k] == win_l.min() and lo[k] < lo[k - swing:k].min():
            sl = (lo[k], k)
        if not np.isfinite(a[i]) or a[i] <= 0 or not np.isfinite(c[i]):
            continue
        if sh is not None and c[i] > sh[0]:
            start = sh[1]
            m = start + int(np.nanargmin(lo[start:i + 1]))
            j = next((x for x in range(m, max(m - lookback, 0) - 1, -1) if c[x] < o[x]), m)
            top, bottom = max(o[j], c[j]), lo[j]
            imp = (c[i] - bottom) / a[i]
            if top > bottom and imp >= min_impulse:
                out.append(Block("LONG", i, j, float(top), float(bottom), round(float(imp), 3)))
            sh = None
        if sl is not None and c[i] < sl[0]:
            start = sl[1]
            m = start + int(np.nanargmax(h[start:i + 1]))
            j = next((x for x in range(m, max(m - lookback, 0) - 1, -1) if c[x] > o[x]), m)
            top, bottom = h[j], min(o[j], c[j])
            imp = (top - c[i]) / a[i]
            if top > bottom and imp >= min_impulse:
                out.append(Block("SHORT", i, j, float(top), float(bottom), round(float(imp), 3)))
            sl = None
    return out


def levels(block: Block, a: float, target_r: float) -> dict[str, float] | None:
    """Entry, stop and targets for a block, or None when the risk is outside 0.15-4 ATR."""
    sgn = 1 if block.side == "LONG" else -1
    entry = block.edge
    stop = block.far - sgn * STOP_PAD_ATR * a
    risk = (entry - stop) * sgn
    if not (a > 0 and MIN_RISK_ATR * a <= risk <= MAX_RISK_ATR * a):
        return None
    return {"entry": entry, "stop": stop, "risk": risk, "r1": entry + sgn * risk, "r2": entry + sgn * 2 * risk,
            "target": entry + sgn * target_r * risk}


def fill(block: Block, bar_open: float, bar_high: float, bar_low: float, stop: float) -> float | None:
    """Fill price of the limit order on one bar, or None. A gap into the zone fills at the open; a gap past the
    stop cancels the order."""
    if block.side == "LONG":
        if bar_open <= stop:
            return None
        if bar_open <= block.top:
            return bar_open
        return block.top if bar_low <= block.top else None
    if bar_open >= stop:
        return None
    if bar_open >= block.bottom:
        return bar_open
    return block.bottom if bar_high >= block.bottom else None


def pending(df: pd.DataFrame, *, wait: int = PENDING_BARS) -> list[tuple[Block, float, float]]:
    """Blocks whose limit order is still waiting after the last bar, with the ATR when each formed (which sets
    the stop, as in the backtest) and the last bar's ATR.

    A block drops out once its order would have filled, price closed through its far edge, or ``wait``
    sessions passed."""
    o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    a = atr(h, lo, c)
    n = len(c)
    out = []
    for b in find_blocks(o, h, lo, c, a):
        if n - 1 - b.formed > wait:
            continue
        lv = levels(b, a[b.formed], 1.0)
        if lv is None:
            continue
        alive = True
        for t in range(b.formed + 1, n):
            if fill(b, o[t], h[t], lo[t], lv["stop"]) is not None or (c[t] - b.far) * (1 if b.side == "LONG" else -1) < 0:
                alive = False
                break
        if alive:
            out.append((b, float(a[b.formed]), float(a[-1])))
    return out


# --- liquidity board ----------------------------------------------------------------------------------------


def avg_range_pct(df: pd.DataFrame, sessions: int = RANGE_SESSIONS) -> float | None:
    """Average (high - low) / open over the last completed sessions, in %."""
    d = df.dropna(subset=["open", "high", "low"]).tail(sessions)
    if len(d) < sessions // 2:
        return None
    r = ((d["high"] - d["low"]) / d["open"] * 100).mean()
    return float(r) if math.isfinite(r) and r > 0 else None


def strength(day_open: float, day_high: float, day_low: float, last: float, avg_pct: float | None) -> float:
    """Signed board score: + clean rise, - clean fall, 0 choppy. 1.0 = an average day's range in one direction."""
    if not avg_pct or not day_open or day_open <= 0:
        return 0.0
    up, down = day_high - day_open, day_open - day_low
    move = last - day_open
    if move > 0 and up > CLEAN_RATIO * down:
        return round(move / day_open * 100 / avg_pct, 3)
    if move < 0 and down > CLEAN_RATIO * up:
        return round(move / day_open * 100 / avg_pct, 3)
    return 0.0


def _sma(c: pd.Series, n: int) -> float | None:
    if len(c) < n:
        return None
    v = float(c.tail(n).mean())
    return v if math.isfinite(v) else None


def suggestion(symbol: str, df: pd.DataFrame, quote: dict[str, Any] | None = None,
               index_up: bool | None = None) -> dict[str, Any] | None:
    """One row for the board: today's score plus the nearest waiting order block on the same side.

    ``df`` holds completed daily bars. ``quote`` (open, high, low, last) is today's session when the market is
    open; without it the last completed bar stands in (an end-of-day board)."""
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) < 60:
        return None
    hist = df
    if quote and all(quote.get(k) for k in ("open", "high", "low", "last")):
        o_, h_, l_, last = (float(quote[k]) for k in ("open", "high", "low", "last"))
        as_of = str(quote.get("time") or "live")
    else:
        bar = df.iloc[-1]
        o_, h_, l_, last = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        hist = df.iloc[:-1]
        as_of = str(df.index[-1])[:10]
    avg = avg_range_pct(hist)
    score = strength(o_, h_, l_, last, avg)
    side = "LONG" if score > 0 else "SHORT" if score < 0 else None
    sma200 = _sma(df["close"], 200)
    trend = None if sma200 is None else ("up" if last > sma200 else "down")
    row: dict[str, Any] = {"symbol": symbol, "as_of": as_of, "last": round(last, 2), "open": round(o_, 2),
                           "change_from_open_pct": round((last / o_ - 1) * 100, 2), "score": score,
                           "avg_range_pct": None if avg is None else round(avg, 2), "side": side, "trend": trend,
                           "plans": None, "block": None}
    if side is None:
        return row
    blocks = [x for x in pending(df) if x[0].side == side]
    if not blocks:
        return row
    # nearest block to the current price, measured to its edge
    b, a, a_now = min(blocks, key=lambda x: abs(last - x[0].edge))
    dist_atr = abs(last - b.edge) / a_now if a_now > 0 else float("inf")
    proximity = max(0.0, 1.0 - dist_atr / 3.0)
    aligned = (trend == "up" and side == "LONG") or (trend == "down" and side == "SHORT")
    index_ok = index_up is None or index_up == (side == "LONG")
    plans = {}
    for pid, p in PROFILES.items():
        lv = levels(b, a, p["target_r"])
        if lv:
            plans[pid] = {k: round(v, 2) for k, v in lv.items()} | {"rr": f"1:{p['target_r']:g}", "exit": p["plan"]}
    if not plans:
        return row
    row["block"] = {"top": round(b.top, 2), "bottom": round(b.bottom, 2), "formed": str(df.index[b.formed])[:10],
                    "candle": str(df.index[b.candle])[:10], "impulse_atr": b.impulse_atr,
                    "distance_atr": round(dist_atr, 2)}
    row["plans"] = plans
    # Ranking as Stoclio describes it: score x (0.55 + 0.45 x proximity). Conviction is a plain checklist, not a
    # fitted model: each item is shown so the user can see why.
    row["rank_score"] = round(abs(score) * (0.55 + 0.45 * proximity), 3)
    checks = {"clean_move": abs(score) >= 1.0, "trend_aligned": aligned, "index_aligned": index_ok,
              "near_block": dist_atr <= 1.5, "strong_break": b.impulse_atr >= 2.5}
    row["checks"] = checks
    row["conviction"] = int(round(100 * sum(checks.values()) / len(checks)))
    return row


def board(rows: list[dict[str, Any]], size: int = BOARD_SIZE) -> dict[str, list[dict[str, Any]]]:
    """Top ``size`` clean risers and fallers, strongest first. Rows with a waiting order block come with plans."""
    bull = sorted((r for r in rows if r and r["score"] > 0), key=lambda r: -r["score"])[:size]
    bear = sorted((r for r in rows if r and r["score"] < 0), key=lambda r: r["score"])[:size]
    choppy = sum(1 for r in rows if r and r["score"] == 0)
    return {"bullish": bull, "bearish": bear, "choppy": choppy}


def block_dict(b: Block) -> dict[str, Any]:
    return asdict(b)


# --- the study and paper trading -------------------------------------------------------------------------------

REPORT = "deploy/alphadesk/studies/2026-12-16_order_block_three_profiles.md"
# Point-in-time top 200 NSE stocks, 2013 to 4 Dec 2026, 10 slots, 0.125% a side (agent/scripts/ob_study.py).
STUDY = {
    "on": "2026-12-16",
    "verdict": ("Failed: all three lose money after costs, do worse than the same trades on random price levels, "
                "and trail the Nifty 200 (+11.9% a year)."),
    "longs": {"ob_low": {"cagr_pct": -5.31, "max_dd_pct": -56.2, "trades": 4407, "win_rate_pct": 41.4, "avg_trade_pct": -0.137,
                         "profit_factor": 0.94, "random_cagr_pct": 0.42, "double_costs_cagr_pct": -12.5},
              "ob_medium": {"cagr_pct": -4.01, "max_dd_pct": -49.5, "trades": 4173, "win_rate_pct": 25.4, "avg_trade_pct": -0.091,
                            "profit_factor": 0.95, "random_cagr_pct": 1.37, "double_costs_cagr_pct": -10.92},
              "ob_high": {"cagr_pct": -4.19, "max_dd_pct": -55.2, "trades": 4810, "win_rate_pct": 32.6, "avg_trade_pct": -0.092,
                          "profit_factor": 0.95, "random_cagr_pct": 1.33, "double_costs_cagr_pct": -12.08}},
}


def study_lines(sid: str) -> list[str]:
    s = STUDY["longs"][sid]
    return [f"Backtest {STUDY['on']}, longs: {s['cagr_pct']:+.1f}% a year, worst fall {s['max_dd_pct']:.0f}%, "
            f"{s['trades']:,} trades, {s['win_rate_pct']:.0f}% won, profit factor {s['profit_factor']:.2f}",
            f"Same trades on random price levels: {s['random_cagr_pct']:+.1f}% a year; Nifty 200 held: +11.9% a year",
            f"At double costs: {s['double_costs_cagr_pct']:+.1f}% a year. Shorts lost more (-9% to -10% a year)"]


def index_up(loader=None) -> bool | None:
    """Is the Nifty 50 above its 200-day average? None when it can't be read (the filter is then skipped)."""
    try:
        if loader is not None:
            closes = list(loader())
        else:
            from backtest.loaders import yahoo_client

            closes = [float(b["close"]) for b in yahoo_client.get_chart("^NSEI", interval="1d", range_="2y") if b.get("close")]
        if len(closes) < 200:
            return None
        return closes[-1] > sum(closes[-200:]) / 200
    except Exception:  # noqa: BLE001
        return None


def todays_fills(df: pd.DataFrame, idx_up: bool | None = None) -> list[dict[str, Any]]:
    """Orders that filled on the last bar, under the study's rules: a block formed in the last PENDING_BARS
    sessions in the trend's direction (stock vs its 200-day average, index the same way when known), the newest
    such block replacing older ones on the same side, not filled, closed through or gapped past before today."""
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) < 210:
        return []
    o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    a = atr(h, lo, c)
    sma = pd.Series(c).rolling(200, min_periods=200).mean().to_numpy()
    t = len(c) - 1
    out = []
    for side in ("LONG", "SHORT"):
        sgn = 1 if side == "LONG" else -1
        if idx_up is not None and idx_up != (side == "LONG"):
            continue
        cands = []
        for b in find_blocks(o, h, lo, c, a):
            f = b.formed
            if b.side != side or not np.isfinite(sma[f]) or (c[f] - sma[f]) * sgn <= 0:
                continue
            lv = levels(b, float(a[f]), 1.0)
            if lv:
                cands.append((b, lv))
        before = [x for x in cands if x[0].formed <= t - 1]
        if not before:
            continue
        b, lv = before[-1]  # the newest block replaces older ones on this side
        dead = False
        for k in range(b.formed + 1, t):
            if fill(b, o[k], h[k], lo[k], lv["stop"]) is not None or (c[k] - b.far) * sgn < 0 or (o[k] - lv["stop"]) * sgn <= 0:
                dead = True
                break
        if dead or t - b.formed > PENDING_BARS:
            continue
        px = fill(b, o[t], h[t], lo[t], lv["stop"])
        if px is None:
            continue
        risk = (px - lv["stop"]) * sgn
        if risk <= 0:
            continue
        same_day_stop = ((lo[t] if sgn == 1 else h[t]) - lv["stop"]) * sgn <= 0
        out.append({"side": side, "entry": float(px), "stop": float(lv["stop"]), "risk": float(risk),
                    "atr": float(a[b.formed]), "as_of": str(df.index[t])[:10], "same_day_stop": same_day_stop,
                    "block": {"top": b.top, "bottom": b.bottom, "formed": str(df.index[b.formed])[:10],
                              "impulse_atr": b.impulse_atr}})
    return out


PAPER_UNIVERSE = "nifty200"
PAPER_SIDES = {"LONG"}  # shorts lost 9-10% a year in the study (and need futures to hold overnight)


def paper_scan(sid: str, *, loader=None, idx_up: bool | None | str = "fetch", risk_inr: float | None = None) -> dict[str, Any]:
    """After the close: open practice trades on the desk ledger for orders that filled today. Paper only.

    Same entry, stop, exit plan and 20-session limit as the study. If today's bar also touched the stop, the trade
    is opened and closed at the stop at once (the study's worst case)."""
    from src.alphadesk import board_paper as bp
    from src.alphadesk.index_lists import members
    from src.alphadesk.strategies import load_bars

    prof = PROFILES[sid]
    if idx_up == "fetch":
        idx_up = index_up()
    syms = [m["symbol"] for m in members(PAPER_UNIVERSE)]
    bars = (loader or load_bars)(syms, 2)
    opened, skipped = [], []
    for sym, df in bars.items():
        for f in todays_fills(df, idx_up):
            if f["side"] not in PAPER_SIDES:
                continue
            sgn = 1 if f["side"] == "LONG" else -1
            row = {"symbol": sym, "side": f["side"], "entry": round(f["entry"], 2), "stop": round(f["stop"], 2),
                   "target": round(f["entry"] + sgn * prof["target_r"] * f["risk"], 2), "atr": round(f["atr"], 4),
                   "as_of": f["as_of"], "name": sym, "score": None, "cautions": [],
                   "reasons": [f"{'Bullish' if sgn == 1 else 'Bearish'} order block {f['block']['bottom']:.2f}-"
                               f"{f['block']['top']:.2f} from {f['block']['formed']}, filled at its edge"]}
            try:
                with bp._LEDGER_LOCK:
                    tr = bp._open_trade(row, risk_inr=float(risk_inr or bp.DEFAULT_RISK_INR), plan=prof["plan"],
                                        strategy_id=sid)
                    tr["strategy_name"] = prof["name"]
                    tr["strategy_id"] = sid
                    bp._save(tr)
                if f["same_day_stop"]:
                    cost = tr["entry"] * bp.COST_PCT / 100
                    bp.close_trade(tr, {"exit_price": row["stop"], "exit_reason": "stop", "exit_date": f["as_of"],
                                        "bars_held": 0, "r_multiple": round(-1 - cost / f["risk"], 4)})
                opened.append({"symbol": sym, "side": f["side"], "entry": row["entry"], "stop": row["stop"],
                               "target": row["target"], "stopped_same_day": f["same_day_stop"]})
            except ValueError as exc:
                skipped.append({"symbol": sym, "why": str(exc)})
    return {"opened": opened, "skipped": skipped, "index_up": idx_up}


# --- the board service (Suggestions > Order blocks page) --------------------------------------------------------

_BOARD_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
BOARD_TTL_S = 60.0  # live scores refresh once a minute, like order-block.com's board


def live_board(universe: str = PAPER_UNIVERSE, *, loader=None, quotes=None, idx_up: bool | None | str = "fetch",
               now: float | None = None) -> dict[str, Any]:
    """The liquidity board with order block plans for one stock list.

    During market hours with a Kite login, today's open/high/low/last come from Kite quotes (one call per 450
    stocks), so the score moves through the day. Otherwise the last NSE closing bar stands in (end-of-day board).
    Order blocks themselves come from daily bars: intraday (5-minute) blocks would need minute candles."""
    import time as _time

    from src.alphadesk.index_lists import members

    t_now = now if now is not None else _time.time()
    real = loader is None and quotes is None  # tests pass their own data and skip the cache
    hit = _BOARD_CACHE.get(universe)
    if real and hit and t_now - hit[0] < BOARD_TTL_S:
        return hit[1]
    syms = [m["symbol"] for m in members(universe)]
    if loader is None:
        from src.alphadesk.strategies import load_bars as loader  # noqa: N813
    bars = loader(syms, 2)
    source = "nse_eod"
    q_today: dict[str, dict[str, Any]] = {}
    if quotes is None:
        try:
            from src.live.profit_guard.feeds import live_quotes

            if live_quotes.active() and live_quotes.session_has_started():
                live_quotes.prime(syms)
                for s in syms:
                    q = live_quotes.quote(s)
                    tb = live_quotes.today_bar(q) if q else None
                    if tb:
                        q_today[s] = {"open": tb["open"], "high": tb["high"], "low": tb["low"], "last": tb["close"]}
        except Exception:  # noqa: BLE001 - no Kite: end-of-day board
            q_today = {}
    else:
        q_today = quotes
    if q_today:
        source = "kite"
    if idx_up == "fetch":
        idx_up = index_up()
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    rows = []
    for s, df in bars.items():
        q = q_today.get(s)
        if q is not None and len(df) and pd.Timestamp(df.index[-1]).date() >= today:
            df = df.iloc[:-1]  # the store already has today's bar: the quote replaces it
        try:
            r = suggestion(s, df, q, idx_up if isinstance(idx_up, bool) else None)
        except Exception:  # noqa: BLE001 - one bad series must not sink the board
            r = None
        if r:
            rows.append(r)
    out = {"universe": universe, "source": source, "stocks": len(rows), "index_up": idx_up,
           "as_of": max((r["as_of"] for r in rows), default=None), **board(rows),
           "profiles": {k: {"name": v["name"], "how": v["how"], "target_r": v["target_r"]} for k, v in PROFILES.items()},
           "study": {"verdict": STUDY["verdict"], "on": STUDY["on"], "report": REPORT,
                     "longs": STUDY["longs"]},
           "disclaimer": "Paper-trading ideas from a rule that failed its backtest. Not advice."}
    if real:
        _BOARD_CACHE[universe] = (t_now, out)
    return out

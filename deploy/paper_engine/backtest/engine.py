"""Vibe-Trading NSE paper-strategy backtester (v2 NSE config).

Pipeline:
  1. Load 1-minute bars, fix splits/demergers, resample to 5m / 15m / 1h / 4h / 1d.
  2. Each strategy scans for setups and simulates its own exit for every candidate
     (exits never depend on portfolio state, so this is exact).
  3. A chronological portfolio pass applies the shared rules: event blackout days,
     ticker lock across strategies, max 3 open per strategy, 1% risk + 25% notional
     sizing on compounding sub-account equity, 3% daily loss stop, India costs.

Fill model: signal on bar close -> fill at next bar open +/- slippage. Stops fill at
stop price (or the bar open if it gapped through). If stop and target are both inside
one bar, the stop is assumed first (conservative).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------- config
SUB_EQUITY = 200_000.0
RISK_PCT = 0.01
NOTIONAL_PCT = 0.25
MAX_OPEN = 3
MIN_RR = 1.8
DAILY_LOSS_STOP = 0.03
SLIPPAGE = 0.0005  # 0.05% per side

# Market-wide no-new-entry days (RBI MPC, Union Budget) for Jan 2022 - Feb 2023.
MACRO_DAYS = {"2022-02-01", "2022-02-10", "2022-04-08", "2022-05-04", "2022-06-08", "2022-08-05",
              "2022-09-30", "2022-12-07", "2023-02-01", "2023-02-08"}


def monthly_expiries(days: list) -> set:
    """Stock F&O monthly expiry = last Thursday trading day of month (or prior trading day)."""
    s = pd.Series(pd.to_datetime(days))
    out = set()
    for (_, _), grp in s.groupby([s.dt.year, s.dt.month]):
        last_thu = grp[grp.dt.weekday == 3].max()
        if pd.isna(last_thu):
            continue
        out.add(last_thu.strftime("%Y-%m-%d"))
    return out


# ----------------------------------------------------------------------------- costs
def trade_costs(entry_value: float, exit_value: float, intraday: bool) -> float:
    """Zerodha-style charges in INR for one round trip (buy value + sell value)."""
    turnover = entry_value + exit_value
    if intraday:
        brokerage = min(20.0, 0.0003 * entry_value) + min(20.0, 0.0003 * exit_value)
        stt = 0.00025 * exit_value          # sell side (approx: sell leg value)
        stamp = 0.00003 * entry_value
    else:
        brokerage = 0.0
        stt = 0.001 * turnover
        stamp = 0.00015 * entry_value
    exch = 0.0000297 * turnover
    sebi = 0.000001 * turnover
    gst = 0.18 * (brokerage + exch + sebi)
    return brokerage + stt + stamp + exch + sebi + gst


# ----------------------------------------------------------------------------- data
def load(path: str) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["symbol"] = df.symbol.astype(str)
    df = df[~df.symbol.str.startswith("MCX") & (df.symbol != "SHRIRAMFIN")]
    df = adjust_corporate_actions(df)
    return df


def adjust_corporate_actions(df: pd.DataFrame) -> pd.DataFrame:
    """Back-adjust prices before any overnight gap > 20% (splits, bonuses, demergers)."""
    df = df.sort_values(["symbol", "ts"]).copy()
    df[["open", "high", "low", "close", "volume"]] = df[["open", "high", "low", "close", "volume"]].astype(float)
    df["d"] = df.ts.dt.normalize()
    daily = df.groupby(["symbol", "d"]).agg(o=("open", "first"), c=("close", "last")).reset_index()
    daily["pc"] = daily.groupby("symbol").c.shift()
    daily["ratio"] = daily.o / daily.pc
    events = daily[(daily.ratio < 0.8) | (daily.ratio > 1.25)]
    events = events[events.symbol != "NIFTY"]
    for _, ev in events.iterrows():
        m = (df.symbol == ev.symbol) & (df.d < ev.d)
        for col in ("open", "high", "low", "close"):
            df.loc[m, col] *= ev.ratio
        df.loc[m, "volume"] /= ev.ratio
    return df.drop(columns="d")


def resample(df1: pd.DataFrame, rule: str) -> pd.DataFrame:
    out = []
    for sym, g in df1.groupby("symbol", sort=False):
        g = g.set_index("ts")
        r = g.resample(rule, origin="start_day", offset="9h15min", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna(subset=["open"])
        r["symbol"] = sym
        out.append(r.reset_index())
    res = pd.concat(out, ignore_index=True)
    res["d"] = res.ts.dt.normalize()
    return res


def resample_4h(df1: pd.DataFrame) -> pd.DataFrame:
    """Two session blocks: 09:15-13:15 and 13:15-15:30."""
    x = df1.copy()
    x["d"] = x.ts.dt.normalize()
    x["blk"] = (x.ts.dt.hour * 60 + x.ts.dt.minute >= 13 * 60 + 15).astype(int)
    g = x.groupby(["symbol", "d", "blk"]).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                               close=("close", "last"), volume=("volume", "sum")).reset_index()
    g["ts"] = g.d + pd.to_timedelta(np.where(g.blk == 0, 9 * 60 + 15, 13 * 60 + 15), unit="m")
    g["ts_end"] = g.d + pd.to_timedelta(np.where(g.blk == 0, 13 * 60 + 15, 15 * 60 + 30), unit="m")
    return g.drop(columns="blk")


# ----------------------------------------------------------------------------- indicators
def wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False).mean()


def atr(h, l, c, n=14):
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return wilder(tr, n)


def rsi(c, n=14):
    d = c.diff()
    up = wilder(d.clip(lower=0), n)
    dn = wilder((-d).clip(lower=0), n)
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def adx(h, l, c, n=14):
    up = h.diff()
    dn = -l.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(h, l, c, n)
    pdi = 100 * wilder(pd.Series(pdm, index=h.index), n) / a
    ndi = 100 * wilder(pd.Series(ndm, index=h.index), n) / a
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
    return wilder(dx.fillna(0), n)


def linreg_end(x: pd.Series, n: int) -> pd.Series:
    """Value of the least-squares line at the last point of each rolling window."""
    vals = x.values.astype(float)
    out = np.full(len(vals), np.nan)
    if len(vals) < n:
        return pd.Series(out, index=x.index)
    w = np.lib.stride_tricks.sliding_window_view(vals, n)
    t = np.arange(n) - (n - 1) / 2
    slope = (w * t).sum(axis=1) / (t ** 2).sum()
    out[n - 1:] = w.mean(axis=1) + slope * (n - 1) / 2
    return pd.Series(out, index=x.index)


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


# ----------------------------------------------------------------------------- trade record
@dataclass
class Cand:
    strategy: str
    symbol: str
    side: int               # +1 long, -1 short
    signal_ts: pd.Timestamp
    entry_ts: pd.Timestamp
    entry: float            # raw price before slippage
    stop: float
    target: float | None
    exit_ts: pd.Timestamp
    exit: float             # raw price before slippage
    exit_reason: str
    intraday: bool
    rr_planned: float
    info: dict = field(default_factory=dict)


def simulate_exit(bars: pd.DataFrame, i0: int, side: int, entry: float, stop: float, target, *,
                  flatten_time=None, trail_atr: pd.Series | None = None, trail_mult=1.5, be_at_r=None,
                  max_days=None, dyn_target: pd.Series | None = None, extra_exit: pd.Series | None = None,
                  close_on_last_day=True):
    """Walk bars from index i0 (entry bar, filled at its open). Returns (exit_idx, price, reason)."""
    o = bars.open.values; h = bars.high.values; l = bars.low.values; c = bars.close.values
    ts = bars.ts.values; days = bars.d.values
    r = abs(entry - stop)
    cur_stop = stop
    best = entry
    trailing = False
    day0 = days[i0]
    day_count = 0
    last_day = days[i0]
    n = len(bars)
    for i in range(i0, n):
        if days[i] != last_day:
            day_count += 1
            last_day = days[i]
            if flatten_time is not None:  # intraday strategy should never cross a day
                return i - 1, c[i - 1], "EOD_FLATTEN"
        if max_days is not None and day_count >= max_days:
            return i - 1, c[i - 1], "TIME"
        # stop first (conservative)
        if side == 1:
            if (i > i0 and o[i] <= cur_stop):
                return i, o[i], "TRAIL" if trailing else "STOP"
            if l[i] <= cur_stop:
                return i, cur_stop, "TRAIL" if trailing else "STOP"
        else:
            if (i > i0 and o[i] >= cur_stop):
                return i, o[i], "TRAIL" if trailing else "STOP"
            if h[i] >= cur_stop:
                return i, cur_stop, "TRAIL" if trailing else "STOP"
        tgt = dyn_target.values[i] if dyn_target is not None else target
        if tgt is not None and not (isinstance(tgt, float) and math.isnan(tgt)):
            if side == 1 and h[i] >= tgt and (i > i0 or tgt > entry):
                return i, max(tgt, o[i]) if i > i0 else tgt, "TARGET"
            if side == -1 and l[i] <= tgt and (i > i0 or tgt < entry):
                return i, min(tgt, o[i]) if i > i0 else tgt, "TARGET"
        # bar-close based exits
        if extra_exit is not None and extra_exit.values[i] and i + 1 < n:
            return i + 1, o[i + 1], "INDICATOR_EXIT"
        if flatten_time is not None:
            t = pd.Timestamp(ts[i])
            if (t.hour, t.minute) >= flatten_time:
                return i, c[i], "EOD_FLATTEN"
        # trailing management on close
        if be_at_r is not None:
            best = max(best, c[i]) if side == 1 else min(best, c[i])
            if not trailing and (best - entry) * side >= be_at_r * r:
                trailing = True
                cur_stop = entry
            if trailing and trail_atr is not None:
                ts_ = best - side * trail_mult * trail_atr.values[i]
                cur_stop = max(cur_stop, ts_) if side == 1 else min(cur_stop, ts_)
    return n - 1, c[n - 1], "END_OF_DATA"


# ============================================================================ strategies
def strat_orb(b5: pd.DataFrame, variant: dict | None = None) -> list[Cand]:
    v = {"rvol": 1.5, "adx": 22, "range_atr_max": 2.0, "gap_max": 0.04, **(variant or {})}
    cands = []
    for sym, g in b5.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["atr"] = atr(g.high, g.low, g.close)
        g["adx"] = adx(g.high, g.low, g.close)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        daily = g.groupby("d").agg(pc=("close", "last"))
        daily["pc"] = daily.pc.shift()
        orng = g[g.tm < 9 * 60 + 30].groupby("d").agg(rh=("high", "max"), rl=("low", "min"), rv=("volume", "sum"),
                                                     op=("open", "first"))
        orng["avg_rv"] = orng.rv.rolling(20, min_periods=10).mean().shift()
        orng = orng.join(daily)
        day_first_idx = g.groupby("d").head(1).index
        for d, row in orng.iterrows():
            if pd.isna(row.avg_rv) or pd.isna(row.pc):
                continue
            rvol = row.rv / row.avg_rv if row.avg_rv > 0 else 0
            gap = abs(row.op / row.pc - 1)
            if rvol <= v["rvol"] or gap > v["gap_max"]:
                continue
            idx = g.index[(g.d == d) & (g.tm >= 9 * 60 + 30) & (g.tm <= 14 * 60 + 40)]
            if len(idx) == 0:
                continue
            width = row.rh - row.rl
            mid = (row.rh + row.rl) / 2
            for i in idx:
                cl = g.close.iat[i]
                side = 1 if cl > row.rh else (-1 if cl < row.rl else 0)
                if side == 0:
                    continue
                # first breakout of the day only
                if g.adx.iat[i] <= v["adx"] or width > v["range_atr_max"] * g.atr.iat[i]:
                    break
                if i + 1 >= len(g) or g.d.iat[i + 1] != d:
                    break
                entry = g.open.iat[i + 1]
                stop = mid
                if (entry - stop) * side <= 0:
                    break
                ei, ex, why = simulate_exit(g, i + 1, side, entry, stop, None, flatten_time=(15, 15),
                                            trail_atr=g.atr, trail_mult=1.5, be_at_r=1.0)
                cands.append(Cand("STRAT_01_ORB", sym, side, g.ts.iat[i], g.ts.iat[i + 1], entry, stop,
                                  entry + side * 2 * abs(entry - stop), g.ts.iat[ei], ex, why, True, 2.0,
                                  {"rvol": round(rvol, 2), "adx": round(g.adx.iat[i], 1)}))
                break
    return cands


def strat_vwap(b5: pd.DataFrame, variant: dict | None = None) -> list[Cand]:
    v = {"adx_max": 20, "band": 2.0, "stop_band": 2.8, "rsi_lo": 28, "rsi_hi": 72, "day_move": 0.03,
         "min_rr": MIN_RR, "min_stop_pct": 0.0, **(variant or {})}
    cands = []
    for sym, g in b5.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["adx"] = adx(g.high, g.low, g.close)
        g["rsi"] = rsi(g.close)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        tp = (g.high + g.low + g.close) / 3
        pv = tp * g.volume
        grp = g.d
        cv = g.volume.groupby(grp).cumsum().replace(0, np.nan)
        g["vwap"] = pv.groupby(grp).cumsum() / cv
        var = (g.volume * (tp - g.vwap) ** 2).groupby(grp).cumsum() / cv
        g["sd"] = np.sqrt(var)
        pc = g.groupby("d").close.last().shift()
        g["pc"] = g.d.map(pc)
        g["daymove"] = g.close / g.pc - 1
        busy_until = None
        i = 0
        n = len(g)
        while i < n - 2:
            if busy_until is not None and i <= busy_until:
                i = busy_until + 1
                continue
            if not (9 * 60 + 20 <= g.tm.iat[i] <= 14 * 60 + 35) or g.sd.iat[i] <= 0 or pd.isna(g.adx.iat[i]):
                i += 1; continue
            if g.adx.iat[i] >= v["adx_max"] or abs(g.daymove.iat[i]) > v["day_move"]:
                i += 1; continue
            lo_band = g.vwap.iat[i] - v["band"] * g.sd.iat[i]
            hi_band = g.vwap.iat[i] + v["band"] * g.sd.iat[i]
            side = 0
            if g.low.iat[i] <= lo_band and g.rsi.iat[i] < v["rsi_lo"]:
                side = 1
            elif g.high.iat[i] >= hi_band and g.rsi.iat[i] > v["rsi_hi"]:
                side = -1
            if side == 0:
                i += 1; continue
            j = i + 1  # confirmation candle
            if g.d.iat[j] != g.d.iat[i] or j + 1 >= n or g.d.iat[j + 1] != g.d.iat[i]:
                i += 1; continue
            bullish = g.close.iat[j] > g.open.iat[j]
            if (side == 1 and not bullish) or (side == -1 and bullish):
                i += 1; continue
            k = j + 1
            entry = g.open.iat[k]
            stop = g.vwap.iat[j] - side * v["stop_band"] * g.sd.iat[j]
            tgt_now = g.vwap.iat[j]
            risk = (entry - stop) * side
            reward = (tgt_now - entry) * side
            if risk <= 0 or reward <= 0 or risk < v["min_stop_pct"] * entry:
                i += 1; continue
            rr = reward / risk
            if rr < v["min_rr"]:
                i += 1; continue
            ei, ex, why = simulate_exit(g, k, side, entry, stop, None, flatten_time=(15, 15), dyn_target=g.vwap)
            cands.append(Cand("STRAT_02_VWAP_MR", sym, side, g.ts.iat[j], g.ts.iat[k], entry, stop, tgt_now,
                              g.ts.iat[ei], ex, why, True, rr, {"rsi": round(g.rsi.iat[i], 1), "adx": round(g.adx.iat[i], 1)}))
            busy_until = ei
            i = ei + 1
    return cands


def strat_relmom(b1h: pd.DataFrame, b4h: pd.DataFrame, bd: pd.DataFrame, variant: dict | None = None) -> list[Cand]:
    v = {"top": 0.10, "exit_top": 0.20, "lookback": 20, "max_days": 10, "strict_rr": False, "ema50_exit": True, "market_filter": False, **(variant or {})}
    # Relative strength rank as of prior day close (no lookahead)
    piv = bd.pivot(index="d", columns="symbol", values="close")
    ret = piv / piv.shift(v["lookback"]) - 1
    rs = ret.sub(ret["NIFTY"], axis=0).drop(columns="NIFTY")
    pct = rs.rank(axis=1, pct=True, ascending=False)  # 0 = strongest
    pct_prior = pct.shift(1)  # known at start of day
    nifty_ok = (piv["NIFTY"] > piv["NIFTY"].rolling(50).mean()).shift(1).fillna(False)
    cands = []
    for sym, g in b1h.groupby("symbol", sort=False):
        if sym == "NIFTY" or sym not in pct.columns:
            continue
        g = g.reset_index(drop=True)
        g["e20"] = ema(g.close, 20); g["e50"] = ema(g.close, 50)
        g["atr"] = atr(g.high, g.low, g.close)
        g["swing"] = g.high.rolling(20).max()
        h4 = b4h[b4h.symbol == sym].sort_values("ts").reset_index(drop=True)
        h4["up"] = ema(h4.close, 20) > ema(h4.close, 50)
        # last completed 4h bar at each 1h bar close
        g["bar_end"] = g.ts + pd.Timedelta(hours=1)
        m = pd.merge_asof(g[["bar_end"]].sort_values("bar_end"), h4[["ts_end", "up"]].sort_values("ts_end"),
                          left_on="bar_end", right_on="ts_end", direction="backward")
        g["trend_up"] = m.up.fillna(False).astype(bool).values
        g["rank"] = g.d.map(pct_prior[sym])
        # daily close rank -> exit next day if out of top 20%
        out_rank = pct[sym] > v["exit_top"]
        last_bar_of_day = g.groupby("d").tail(1).index
        g["rank_exit"] = False
        g.loc[last_bar_of_day, "rank_exit"] = g.loc[last_bar_of_day, "d"].map(out_rank).fillna(False).astype(bool).values
        g["ind_exit"] = ((g.close < g.e50) & v["ema50_exit"]) | g.rank_exit
        g["mkt_ok"] = g.d.map(nifty_ok).fillna(False).astype(bool) if v["market_filter"] else True
        i, n = 60, len(g)
        while i < n - 1:
            ok = (g["rank"].iat[i] <= v["top"]) and g.trend_up.iat[i] and bool(g["mkt_ok"].iat[i] if v["market_filter"] else True) and g.low.iat[i] <= g.e20.iat[i] < g.close.iat[i]
            if not ok:
                i += 1; continue
            k = i + 1
            entry = g.open.iat[k]
            stop = entry - 2.0 * g.atr.iat[i]
            r = entry - stop
            swing = g.swing.iat[i]
            if v["strict_rr"]:
                if (swing - entry) / r < MIN_RR:
                    i += 1; continue
                chk = swing
            else:
                chk = swing if (swing - entry) / r >= MIN_RR else entry + 2 * r
            ei, ex, why = simulate_exit(g, k, 1, entry, stop, None, extra_exit=g.ind_exit, max_days=v["max_days"])
            cands.append(Cand("STRAT_03_REL_MOM", sym, 1, g.ts.iat[i], g.ts.iat[k], entry, stop, chk,
                              g.ts.iat[ei], ex, why, False, (chk - entry) / r, {"rank": round(g["rank"].iat[i], 3)}))
            i = ei + 1
    return cands


def strat_squeeze(b15: pd.DataFrame, variant: dict | None = None) -> list[Cand]:
    v = {"min_bars": 6, "target_r": 2.5, "long_days": 3, "allow_short": True, "intraday_only": False, **(variant or {})}
    cands = []
    for sym, g in b15.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        sma = g.close.rolling(20).mean(); sd = g.close.rolling(20).std(ddof=0)
        e20 = ema(g.close, 20); a = atr(g.high, g.low, g.close, 20)
        bbu, bbl = sma + 2 * sd, sma - 2 * sd
        kcu, kcl = e20 + 1.5 * a, e20 - 1.5 * a
        sq = (bbu < kcu) & (bbl > kcl)
        run = sq.groupby((~sq).cumsum()).cumsum()
        hh = g.high.rolling(20).max(); ll = g.low.rolling(20).min()
        x = g.close - ((hh + ll) / 2 + sma) / 2
        # TTM momentum: linear regression value of x over 20 bars
        mom = linreg_end(x, 20)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        i, n = 40, len(g)
        while i < n - 1:
            fired = (not sq.iat[i]) and sq.iat[i - 1] and run.iat[i - 1] >= v["min_bars"]
            if not fired or pd.isna(mom.iat[i]):
                i += 1; continue
            side = 1 if mom.iat[i] > 0 else -1
            # momentum must have crossed zero within the last 3 bars, or be accelerating in direction
            crossed = any(np.sign(mom.iat[j]) != side for j in range(max(0, i - 3), i))
            accel = (mom.iat[i] - mom.iat[i - 1]) * side > 0
            if not (crossed or accel):
                i += 1; continue
            if side == -1 and not v["allow_short"]:
                i += 1; continue
            if g.tm.iat[i] > 14 * 60 + 30 or g.tm.iat[i] < 9 * 60 + 15 + 15:
                i += 1; continue
            k = i + 1
            if g.d.iat[k] != g.d.iat[i]:
                i += 1; continue
            entry = g.open.iat[k]
            stop = sma.iat[i] - side * 0.0  # opposite side of midline
            r = (entry - stop) * side
            if r <= 0 or r < 0.0015 * entry:   # skip if stop is on the wrong side or absurdly tight
                i += 1; continue
            tgt = entry + side * v["target_r"] * r
            if side == -1 or v["intraday_only"]:
                ei, ex, why = simulate_exit(g, k, side, entry, stop, tgt, flatten_time=(15, 15))
                intraday = True
            else:
                ei, ex, why = simulate_exit(g, k, side, entry, stop, tgt, max_days=v["long_days"])
                intraday = False
            cands.append(Cand("STRAT_04_VOL_SQZ", sym, side, g.ts.iat[i], g.ts.iat[k], entry, stop, tgt,
                              g.ts.iat[ei], ex, why, intraday, v["target_r"], {"squeeze_bars": int(run.iat[i - 1])}))
            i = ei + 1
    return cands


def strat_sentdiv(b15: pd.DataFrame, variant: dict | None = None) -> list[Cand]:
    v = {"drop": 0.025, "vol_mult": 1.5, "min_rr": MIN_RR, **(variant or {})}
    cands = []
    for sym, g in b15.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["e9"] = ema(g.close, 9)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        pc = g.groupby("d").close.last().shift()
        g["pc"] = g.d.map(pc)
        g["cumv"] = g.groupby("d").volume.cumsum()
        g["slot"] = g.groupby("d").cumcount()
        avg = g.pivot_table(index="d", columns="slot", values="cumv").rolling(20, min_periods=10).mean().shift()
        avg_long = avg.stack().rename("avg_cumv").reset_index()
        g = g.merge(avg_long, on=["d", "slot"], how="left")
        g["daylow"] = g.groupby("d").low.cummin()
        n = len(g)
        for d, idx in g.groupby("d").groups.items():
            idx = list(idx)
            dropped = False
            for i in idx:
                if pd.isna(g.pc.iat[i]) or pd.isna(g.avg_cumv.iat[i]):
                    break
                if not dropped:
                    if g.close.iat[i] <= g.pc.iat[i] * (1 - v["drop"]) and g.cumv.iat[i] > v["vol_mult"] * g.avg_cumv.iat[i]:
                        dropped = True
                    continue
                if g.tm.iat[i] > 15 * 60:
                    break
                if g.close.iat[i] > g.e9.iat[i] and g.close.iat[i] < g.pc.iat[i]:
                    k = i + 1
                    if k >= n:
                        break
                    entry = g.open.iat[k]
                    stop = g.daylow.iat[i] * 0.999
                    low = g.daylow.iat[i]
                    tgt = low + 0.5 * (g.pc.iat[i] - low)
                    r = entry - stop
                    if r <= 0 or tgt <= entry or (tgt - entry) / r < v["min_rr"]:
                        break
                    ei, ex, why = simulate_exit(g, k, 1, entry, stop, tgt, max_days=2)
                    cands.append(Cand("STRAT_05_SENT_DIV", sym, 1, g.ts.iat[i], g.ts.iat[k], entry, stop, tgt,
                                      g.ts.iat[ei], ex, why, False, (tgt - entry) / r,
                                      {"drop_pct": round((low / g.pc.iat[i] - 1) * 100, 2)}))
                    break
    return cands


# ============================================================================ portfolio
def run_portfolio(cands: list[Cand], blackout_days: set, notional_pct=NOTIONAL_PCT, ticker_lock=True) -> pd.DataFrame:
    """Chronological pass applying shared rules. Returns accepted trades with INR P&L."""
    events = sorted(cands, key=lambda c: (c.entry_ts, c.strategy, c.symbol))
    equity = {}
    day_start_equity = {}
    day_pnl = {}
    open_pos = []  # (exit_ts, strategy, symbol, pnl)
    locks = {}
    rows = []
    rejects = {}

    def settle(upto):
        nonlocal open_pos
        still = []
        for p in sorted(open_pos, key=lambda x: x[0]):
            if p[0] <= upto:
                equity[p[1]] = equity.get(p[1], SUB_EQUITY) + p[3]
                dk = (p[1], pd.Timestamp(p[0]).normalize())
                day_pnl[dk] = day_pnl.get(dk, 0.0) + p[3]
                locks.pop(p[2], None)
            else:
                still.append(p)
        open_pos = still

    for c in events:
        settle(c.entry_ts)
        s = c.strategy
        eq = equity.get(s, SUB_EQUITY)
        day = c.entry_ts.normalize()
        rej = None
        if c.entry_ts.strftime("%Y-%m-%d") in blackout_days:
            rej = "EVENT_BLACKOUT"
        elif ticker_lock and c.symbol in locks:
            rej = "TICKER_LOCKED"
        elif sum(1 for p in open_pos if p[1] == s) >= MAX_OPEN:
            rej = "MAX_POSITIONS"
        elif day_pnl.get((s, day), 0.0) <= -DAILY_LOSS_STOP * day_start_equity.setdefault((s, day), eq):
            rej = "DAILY_LOSS_STOP"
        elif c.rr_planned < MIN_RR - 1e-9:
            rej = "RR_TOO_LOW"
        if rej:
            rejects[(s, rej)] = rejects.get((s, rej), 0) + 1
            continue
        day_start_equity.setdefault((s, day), eq)
        e_fill = c.entry * (1 + c.side * SLIPPAGE)
        x_fill = c.exit * (1 - c.side * SLIPPAGE)
        rps = abs(e_fill - c.stop)
        if rps <= 0:
            continue
        qty = math.floor(RISK_PCT * eq / rps)
        qty = min(qty, math.floor(notional_pct * eq / e_fill))
        if qty < 1:
            rejects[(s, "RISK_LIMIT")] = rejects.get((s, "RISK_LIMIT"), 0) + 1
            continue
        gross = (x_fill - e_fill) * c.side * qty
        buy_v, sell_v = (e_fill * qty, x_fill * qty) if c.side == 1 else (x_fill * qty, e_fill * qty)
        cost = trade_costs(buy_v, sell_v, c.intraday)
        pnl = gross - cost
        r_mult = (c.exit - c.entry) * c.side / abs(c.entry - c.stop)  # raw R before costs/slippage
        rows.append({"strategy": s, "symbol": c.symbol, "side": "LONG" if c.side == 1 else "SHORT",
                     "signal_ts": c.signal_ts, "entry_ts": c.entry_ts, "exit_ts": c.exit_ts,
                     "entry": round(e_fill, 2), "stop": round(c.stop, 2),
                     "target": round(c.target, 2) if c.target else None, "exit": round(x_fill, 2),
                     "exit_reason": c.exit_reason, "qty": qty, "notional": round(e_fill * qty),
                     "risk_inr": round(rps * qty, 0), "gross_inr": round(gross, 2), "cost_inr": round(cost, 2),
                     "pnl_inr": round(pnl, 2), "r_raw": round(r_mult, 3),
                     "r_net": round(pnl / (rps * qty), 3), "equity_before": round(eq, 2), "intraday": c.intraday,
                     **{f"sig_{k}": val for k, val in c.info.items()}})
        open_pos.append((c.exit_ts, s, c.symbol, pnl))
        locks[c.symbol] = s
    settle(pd.Timestamp.max)
    trades = pd.DataFrame(rows)
    trades.attrs["rejects"] = rejects
    trades.attrs["final_equity"] = equity
    return trades


def metrics(t: pd.DataFrame) -> dict:
    if len(t) == 0:
        return {"trades": 0}
    w = t[t.pnl_inr > 0]; l = t[t.pnl_inr <= 0]
    pf = w.pnl_inr.sum() / abs(l.pnl_inr.sum()) if len(l) and l.pnl_inr.sum() != 0 else np.inf
    t = t.sort_values("exit_ts")
    eq = SUB_EQUITY + t.pnl_inr.cumsum()
    peak = np.maximum.accumulate(np.concatenate([[SUB_EQUITY], eq.values]))[1:]
    dd = ((eq - peak) / peak).min()
    return {"trades": len(t), "win_rate": len(w) / len(t), "profit_factor": pf,
            "net_pnl_inr": t.pnl_inr.sum(), "return_pct": t.pnl_inr.sum() / SUB_EQUITY * 100,
            "max_dd_pct": dd * 100, "avg_r_net": t.r_net.mean(), "avg_r_raw": t.r_raw.mean(),
            "avg_win_inr": w.pnl_inr.mean() if len(w) else 0, "avg_loss_inr": l.pnl_inr.mean() if len(l) else 0,
            "costs_inr": t.cost_inr.sum(), "gross_inr": t.gross_inr.sum(),
            "avg_notional": t.notional.mean(), "avg_risk_inr": t.risk_inr.mean()}

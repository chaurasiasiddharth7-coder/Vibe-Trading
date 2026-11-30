"""Improved strategy variants. Same fill/cost/portfolio model as engine.py.

Design aim from the v2 backtest: every strategy had a thin edge eaten by friction
(stops 0.3-0.9% from entry vs ~0.15-0.2% round-trip cost). So each variant tries to
(a) widen the stop relative to cost (higher timeframe or min stop width),
(b) let winners run further (bigger R targets / looser trails), and
(c) trade only with the market (NIFTY / daily trend filters).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine import Cand, simulate_exit, atr, adx, rsi, ema, linreg_end, MIN_RR


def nifty_context(b: pd.DataFrame) -> pd.DataFrame:
    n = b[b.symbol == "NIFTY"][["ts", "d", "close"]].rename(columns={"close": "n_close"}).copy()
    pc = n.groupby("d").n_close.last().shift()
    n["n_chg"] = n.n_close / n.d.map(pc) - 1
    return n[["ts", "n_chg"]]


def daily_trend(bd: pd.DataFrame) -> pd.DataFrame:
    """Per symbol per day, using PRIOR day data: close vs 50-day SMA."""
    x = bd.sort_values(["symbol", "d"]).copy()
    x["sma50"] = x.groupby("symbol").close.transform(lambda s: s.rolling(50).mean())
    x["up"] = (x.close > x.sma50).groupby(x.symbol).shift(1)
    x["dn"] = (x.close < x.sma50).groupby(x.symbol).shift(1)
    return x[["symbol", "d", "up", "dn"]]


# ----------------------------------------------------------------------------- ORB
def orb2(b5, bd, v):
    v = {"range_min": 15, "rvol": 1.5, "adx": 22, "gap_max": 0.04, "target_r": None, "trail_mult": 1.5,
         "be_r": 1.0, "min_width_pct": 0.0, "max_width_pct": 9.9, "align": None, "last_entry": 13 * 60, **v}
    nctx = nifty_context(b5).set_index("ts").n_chg
    tr = daily_trend(bd)
    cands = []
    rng_end = 9 * 60 + 15 + v["range_min"]
    for sym, g in b5.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["atr"] = atr(g.high, g.low, g.close); g["adx"] = adx(g.high, g.low, g.close)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        g["n_chg"] = g.ts.map(nctx)
        t = tr[tr.symbol == sym].set_index("d")
        pc = g.groupby("d").close.last().shift()
        orng = g[g.tm < rng_end].groupby("d").agg(rh=("high", "max"), rl=("low", "min"), rv=("volume", "sum"), op=("open", "first"))
        orng["avg_rv"] = orng.rv.rolling(20, min_periods=10).mean().shift()
        orng["pc"] = pc
        for d, row in orng.iterrows():
            if pd.isna(row.avg_rv) or pd.isna(row.pc) or row.avg_rv <= 0:
                continue
            rvol = row.rv / row.avg_rv
            if rvol <= v["rvol"] or abs(row.op / row.pc - 1) > v["gap_max"]:
                continue
            width_pct = (row.rh - row.rl) / row.op
            if width_pct < v["min_width_pct"] or width_pct > v["max_width_pct"]:
                continue
            idx = g.index[(g.d == d) & (g.tm >= rng_end) & (g.tm <= v["last_entry"])]
            mid = (row.rh + row.rl) / 2
            for i in idx:
                cl = g.close.iat[i]
                side = 1 if cl > row.rh else (-1 if cl < row.rl else 0)
                if side == 0:
                    continue
                if g.adx.iat[i] <= v["adx"]:
                    break
                if v["align"] == "nifty" and not (np.sign(g.n_chg.iat[i]) == side):
                    break
                if v["align"] == "trend":
                    up = t.up.get(d); dn = t.dn.get(d)
                    if not ((side == 1 and up is True) or (side == -1 and dn is True)):
                        break
                if i + 1 >= len(g) or g.d.iat[i + 1] != d:
                    break
                entry = g.open.iat[i + 1]; stop = mid
                if (entry - stop) * side <= 0:
                    break
                r = abs(entry - stop)
                tgt = entry + side * v["target_r"] * r if v["target_r"] else None
                ei, ex, why = simulate_exit(g, i + 1, side, entry, stop, tgt, flatten_time=(15, 15),
                                            trail_atr=g.atr if v["trail_mult"] else None, trail_mult=v["trail_mult"] or 0,
                                            be_at_r=v["be_r"])
                cands.append(Cand("STRAT_01_ORB", sym, side, g.ts.iat[i], g.ts.iat[i + 1], entry, stop,
                                  tgt or entry + side * 2 * r, g.ts.iat[ei], ex, why, True, v["target_r"] or 2.0, {}))
                break
    return cands


# ----------------------------------------------------------------------------- VWAP
def vwap2(bx, v):
    """bx: 5m or 15m bars."""
    v = {"adx_max": 20, "band": 2.0, "stop_band": 2.8, "rsi_lo": 28, "rsi_hi": 72, "day_move": 0.03,
         "start": 10 * 60 + 15, "last": 14 * 60 + 30, "min_stop_pct": 0.0, "sides": (1, -1), "min_rr": MIN_RR,
         "atr_stop": None, **v}
    cands = []
    for sym, g in bx.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["adx"] = adx(g.high, g.low, g.close); g["rsi"] = rsi(g.close); g["atr"] = atr(g.high, g.low, g.close)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        tp = (g.high + g.low + g.close) / 3
        cv = g.volume.groupby(g.d).cumsum().replace(0, np.nan)
        g["vwap"] = (tp * g.volume).groupby(g.d).cumsum() / cv
        g["sd"] = np.sqrt((g.volume * (tp - g.vwap) ** 2).groupby(g.d).cumsum() / cv)
        pc = g.groupby("d").close.last().shift()
        g["dm"] = g.close / g.d.map(pc) - 1
        lo = (g.vwap - v["band"] * g.sd).values; hi = (g.vwap + v["band"] * g.sd).values
        cond_l = (g.low.values <= lo) & (g.rsi.values < v["rsi_lo"])
        cond_s = (g.high.values >= hi) & (g.rsi.values > v["rsi_hi"])
        base_ok = (g.tm.values >= v["start"]) & (g.tm.values <= v["last"]) & (g.adx.values < v["adx_max"]) & \
                  (np.abs(g.dm.values) <= v["day_move"]) & (g.sd.values > 0)
        hits = np.where(base_ok & (cond_l | cond_s))[0]
        busy = -1
        n = len(g)
        for i in hits:
            if i <= busy or i + 2 >= n:
                continue
            side = 1 if cond_l[i] else -1
            if side not in v["sides"]:
                continue
            j, k = i + 1, i + 2
            if g.d.iat[j] != g.d.iat[i] or g.d.iat[k] != g.d.iat[i]:
                continue
            bull = g.close.iat[j] > g.open.iat[j]
            if (side == 1) != bull:
                continue
            entry = g.open.iat[k]
            band_stop = g.vwap.iat[j] - side * v["stop_band"] * g.sd.iat[j]
            stop = band_stop
            if v["atr_stop"]:
                atr_stop = entry - side * v["atr_stop"] * g.atr.iat[j]
                stop = min(band_stop, atr_stop) if side == 1 else max(band_stop, atr_stop)
            risk = (entry - stop) * side; reward = (g.vwap.iat[j] - entry) * side
            if risk <= 0 or reward <= 0 or risk < v["min_stop_pct"] * entry or reward / risk < v["min_rr"]:
                continue
            ei, ex, why = simulate_exit(g, k, side, entry, stop, None, flatten_time=(15, 15), dyn_target=g.vwap)
            cands.append(Cand("STRAT_02_VWAP_MR", sym, side, g.ts.iat[j], g.ts.iat[k], entry, stop, g.vwap.iat[j],
                              g.ts.iat[ei], ex, why, True, reward / risk, {}))
            busy = ei
    return cands


# ----------------------------------------------------------------------------- REL_MOM (daily)
def relmom_daily(bd, v):
    v = {"top": 0.10, "exit_top": 0.30, "lookback": 20, "max_days": 20, "atr_mult": 2.0, "market_filter": True,
         "exit": "ema50", "trail_mult": None, **v}
    x = bd.copy(); x["ts"] = x.d
    piv = x.pivot(index="d", columns="symbol", values="close")
    ret = piv / piv.shift(v["lookback"]) - 1
    pct = ret.sub(ret["NIFTY"], axis=0).drop(columns="NIFTY").rank(axis=1, pct=True, ascending=False)
    mkt = (piv["NIFTY"] > piv["NIFTY"].rolling(50).mean())
    cands = []
    for sym, g in x.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.sort_values("d").reset_index(drop=True)
        g["e20"] = ema(g.close, 20); g["e50"] = ema(g.close, 50); g["atr"] = atr(g.high, g.low, g.close)
        g["rank"] = g.d.map(pct[sym]); g["mkt"] = g.d.map(mkt).fillna(False).astype(bool)
        ind = (g["rank"] > v["exit_top"])
        if v["exit"] == "ema50":
            ind = ind | (g.close < g.e50)
        elif v["exit"] == "ema20":
            ind = ind | (g.close < g.e20)
        i, n = 60, len(g)
        while i < n - 1:
            ok = (g["rank"].iat[i] <= v["top"]) and (g.e20.iat[i] > g.e50.iat[i]) and \
                 (g.low.iat[i] <= g.e20.iat[i] < g.close.iat[i]) and (g.mkt.iat[i] or not v["market_filter"])
            if not ok:
                i += 1; continue
            k = i + 1
            entry = g.open.iat[k]; stop = entry - v["atr_mult"] * g.atr.iat[i]; r = entry - stop
            swing = g.high.iloc[max(0, i - 20):i + 1].max()
            chk = swing if (swing - entry) / r >= MIN_RR else entry + 2 * r
            ei, ex, why = simulate_exit(g, k, 1, entry, stop, None, extra_exit=ind, max_days=v["max_days"],
                                        trail_atr=g.atr if v["trail_mult"] else None, trail_mult=v["trail_mult"] or 0,
                                        be_at_r=1.0 if v["trail_mult"] else None)
            cands.append(Cand("STRAT_03_REL_MOM", sym, 1, g.ts.iat[i], g.ts.iat[k], entry, stop, chk,
                              g.ts.iat[ei], ex, why, False, (chk - entry) / r, {}))
            i = ei + 1
    return cands


# ----------------------------------------------------------------------------- SQUEEZE
def squeeze2(bx, bd, v):
    v = {"min_bars": 6, "target_r": 2.5, "hold_days": 0, "trend": False, "sides": (1, -1), "min_stop_pct": 0.0015,
         "last": 14 * 60 + 30, **v}
    tr = daily_trend(bd)
    cands = []
    for sym, g in bx.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        sma = g.close.rolling(20).mean(); sd = g.close.rolling(20).std(ddof=0)
        e20 = ema(g.close, 20); a = atr(g.high, g.low, g.close, 20)
        sq = ((sma + 2 * sd) < (e20 + 1.5 * a)) & ((sma - 2 * sd) > (e20 - 1.5 * a))
        run = sq.groupby((~sq).cumsum()).cumsum()
        hh = g.high.rolling(20).max(); ll = g.low.rolling(20).min()
        mom = linreg_end(g.close - ((hh + ll) / 2 + sma) / 2, 20)
        g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        t = tr[tr.symbol == sym].set_index("d")
        fired = (~sq) & sq.shift(1, fill_value=False) & (run.shift(1, fill_value=0) >= v["min_bars"])
        i, n = 40, len(g)
        for i in np.where(fired.values)[0]:
            if i < 40 or i + 1 >= n or pd.isna(mom.iat[i]):
                continue
            if cands and cands[-1].symbol == sym and g.ts.iat[i] <= cands[-1].exit_ts:
                continue
            side = 1 if mom.iat[i] > 0 else -1
            crossed = any(np.sign(mom.iat[j]) != side for j in range(i - 3, i))
            accel = (mom.iat[i] - mom.iat[i - 1]) * side > 0
            if not (crossed or accel) or side not in v["sides"]:
                continue
            if g.tm.iat[i] > v["last"] or g.d.iat[i + 1] != g.d.iat[i]:
                continue
            if v["trend"]:
                d = g.d.iat[i]
                if not ((side == 1 and t.up.get(d) is True) or (side == -1 and t.dn.get(d) is True)):
                    continue
            k = i + 1
            entry = g.open.iat[k]; stop = sma.iat[i]; r = (entry - stop) * side
            if r <= 0 or r < v["min_stop_pct"] * entry:
                continue
            tgt = entry + side * v["target_r"] * r
            overnight = v["hold_days"] > 0 and side == 1
            if overnight:
                ei, ex, why = simulate_exit(g, k, side, entry, stop, tgt, max_days=v["hold_days"])
            else:
                ei, ex, why = simulate_exit(g, k, side, entry, stop, tgt, flatten_time=(15, 15))
            cands.append(Cand("STRAT_04_VOL_SQZ", sym, side, g.ts.iat[i], g.ts.iat[k], entry, stop, tgt,
                              g.ts.iat[ei], ex, why, not overnight, v["target_r"], {}))
    return cands


# ----------------------------------------------------------------------------- SENT_DIV
def sentdiv2(b15, v):
    v = {"drop": 0.025, "vol_mult": 1.5, "nifty_max": None, "nifty_min": None, "reclaim": "ema9", "min_rr": MIN_RR,
         "target": "half", "hold_days": 2, **v}
    nctx = nifty_context(b15).set_index("ts").n_chg
    cands = []
    for sym, g in b15.groupby("symbol", sort=False):
        if sym == "NIFTY":
            continue
        g = g.reset_index(drop=True)
        g["e9"] = ema(g.close, 9); g["tm"] = g.ts.dt.hour * 60 + g.ts.dt.minute
        g["pc"] = g.d.map(g.groupby("d").close.last().shift())
        g["cumv"] = g.groupby("d").volume.cumsum(); g["slot"] = g.groupby("d").cumcount()
        avg = g.pivot_table(index="d", columns="slot", values="cumv").rolling(20, min_periods=10).mean().shift()
        g = g.merge(avg.stack().rename("avg_cumv").reset_index(), on=["d", "slot"], how="left")
        g["daylow"] = g.groupby("d").low.cummin(); g["n_chg"] = g.ts.map(nctx)
        tp = (g.high + g.low + g.close) / 3
        g["vwap"] = (tp * g.volume).groupby(g.d).cumsum() / g.cumv.replace(0, np.nan)
        n = len(g)
        trig = (g.close <= g.pc * (1 - v["drop"])) & (g.cumv > v["vol_mult"] * g.avg_cumv)
        if v["nifty_max"] is not None:     # market-driven drop: NIFTY also down at least this much
            trig &= g.n_chg <= v["nifty_max"]
        if v["nifty_min"] is not None:     # idiosyncratic drop: NIFTY not down much
            trig &= g.n_chg >= v["nifty_min"]
        ref = g.e9 if v["reclaim"] == "ema9" else g.vwap
        for d, idx in g.groupby("d").groups.items():
            idx = np.array(idx)
            t_idx = idx[trig.values[idx]]
            if len(t_idx) == 0:
                continue
            for i in idx[idx > t_idx[0]]:
                if g.tm.iat[i] > 15 * 60:
                    break
                if g.close.iat[i] > ref.iat[i] and g.close.iat[i] < g.pc.iat[i]:
                    k = i + 1
                    if k >= n:
                        break
                    entry = g.open.iat[k]; low = g.daylow.iat[i]; stop = low * 0.999
                    tgt = low + (0.5 if v["target"] == "half" else 1.0) * (g.pc.iat[i] - low)
                    r = entry - stop
                    if r <= 0 or tgt <= entry or (tgt - entry) / r < v["min_rr"]:
                        break
                    ei, ex, why = simulate_exit(g, k, 1, entry, stop, tgt, max_days=v["hold_days"])
                    cands.append(Cand("STRAT_05_SENT_DIV", sym, 1, g.ts.iat[i], g.ts.iat[k], entry, stop, tgt,
                                      g.ts.iat[ei], ex, why, False, (tgt - entry) / r, {}))
                    break
    return cands

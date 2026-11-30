"""Indicators, strategy rules and the trade manager. Same rules as the backtests in vt_mvp/backtest.
Every strategy answers three questions for one stock on one day (bar index i):
  signal(g, i, ctx)  -> an entry plan dict, or None
  near(g, i, ctx)    -> 0-99 "setting up" score for the screener ranking, with a short reason
  exits              -> the trade-manager settings used once the position is open
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------- indicators
def wilder(s, n):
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


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def linreg_end(x, n):
    vals = x.values.astype(float)
    out = np.full(len(vals), np.nan)
    if len(vals) >= n:
        w = np.lib.stride_tricks.sliding_window_view(vals, n)
        t = np.arange(n) - (n - 1) / 2
        out[n - 1:] = w.mean(axis=1) + ((w * t).sum(axis=1) / (t ** 2).sum()) * (n - 1) / 2
    return pd.Series(out, index=x.index)


def prep(g: pd.DataFrame) -> pd.DataFrame:
    g = g.sort_index().copy()
    c = g.close
    g["sma5"] = c.rolling(5).mean(); g["sma20"] = c.rolling(20).mean()
    g["sma50"] = c.rolling(50).mean(); g["sma200"] = c.rolling(200).mean()
    g["sd20"] = c.rolling(20).std(ddof=0)
    g["e20"] = ema(c, 20); g["e50"] = ema(c, 50)
    g["atr"] = atr(g.high, g.low, c); g["atr20"] = atr(g.high, g.low, c, 20)
    g["rsi2"] = rsi(c, 2); g["rsi14"] = rsi(c, 14)
    g["vol20"] = g.volume.rolling(20).mean()
    g["swing_low10"] = g.low.rolling(10).min()
    g["close_pos"] = (c - g.low) / (g.high - g.low).replace(0, np.nan)
    # squeeze
    kcu = g.e20 + 1.5 * g.atr20; kcl = g.e20 - 1.5 * g.atr20
    sq = ((g.sma20 + 2 * g.sd20) < kcu) & ((g.sma20 - 2 * g.sd20) > kcl)
    g["sq"] = sq
    g["sq_run"] = sq.groupby((~sq).cumsum()).cumsum()
    hh = g.high.rolling(20).max(); ll = g.low.rolling(20).min()
    g["mom"] = linreg_end(c - ((hh + ll) / 2 + g.sma20) / 2, 20)
    # bases / highs
    g["hi20_prev"] = g.high.rolling(20).max().shift(); g["lo20_prev"] = g.low.rolling(20).min().shift()
    g["hi250_prev"] = g.high.rolling(250).max().shift()
    g["lo20"] = g.low.rolling(20).min()
    # RSI divergence (bullish)
    ll20 = g.low <= g.low.rolling(20).min()
    prev_r = g.rsi14.where(ll20).shift(1).ffill(limit=30)
    prev_p = g.low.where(ll20).shift(1).ffill(limit=30)
    div = ll20 & (g.low < prev_p) & (g.rsi14 > prev_r + 3) & (g.rsi14 < 40)
    g["div_armed"] = div.astype(float).rolling(5).max().fillna(0).astype(bool)
    return g


# ----------------------------------------------------------------------------- trade manager
def manage_step(pos: dict, bar: pd.Series, prev_bar: pd.Series | None, exit_signal: bool):
    """Advance an open long position by one daily bar. Returns (closed, fill_price, reason, pos)."""
    o, h, l, c = bar.open, bar.high, bar.low, bar.close
    e, r = pos["entry"], pos["entry"] - pos["init_stop"]
    stop = pos["stop"]
    pos["bars"] += 1
    if pos.get("pending_exit"):            # exit signalled yesterday -> out at today's open
        return True, o, pos["pending_exit"], pos
    if pos["bars"] > 1 and o <= stop:
        return True, o, "TRAIL" if pos["trailing"] else "STOP", pos
    if l <= stop:
        return True, stop, ("BE" if stop == e else "TRAIL") if pos["trailing"] else "STOP", pos
    tr = pos.get("target_r")
    if tr and h >= e + tr * r:
        px = max(e + tr * r, o) if pos["bars"] > 1 else e + tr * r
        return True, px, "TARGET", pos
    # end-of-bar management
    pos["best"] = max(pos["best"], c)
    if pos.get("be_at") is not None and pos["best"] - e >= pos["be_at"] * r and stop < e:
        stop = e; pos["trailing"] = True
    if pos.get("trail_mult") and pos["best"] - e >= r:
        pos["trailing"] = True
        stop = max(stop, pos["best"] - pos["trail_mult"] * bar.atr)
    pos["stop"] = stop
    if exit_signal:
        pos["pending_exit"] = "SIGNAL"
    elif pos.get("max_days") and pos["bars"] >= pos["max_days"]:
        pos["pending_exit"] = "TIME"
    return False, None, None, pos


TREND_EXIT = {"be_at": 1.0, "trail_mult": 3.0, "max_days": 40}


# ----------------------------------------------------------------------------- strategies
def _up(g, i):
    return g.close.iat[i] > g.sma200.iat[i] and g.sma50.iat[i] > g.sma200.iat[i]


def sqz_signal(g, i, ctx, v5=False):
    if i < 1 or not (not g.sq.iat[i] and g.sq.iat[i - 1] and g.sq_run.iat[i - 1] >= 6):
        return None
    if not (g.mom.iat[i] > 0 and g.mom.iat[i] > g.mom.iat[i - 1] and _up(g, i)):
        return None
    if v5 and not g.close_pos.iat[i] >= 0.7:
        return None
    return {"order": "open", "stop_rule": "smart" if v5 else ("ref", g.sma20.iat[i]), "why": f"squeeze of {int(g.sq_run.iat[i-1])} days released, momentum rising"}


def sqz_near(g, i, ctx):
    if g.sq.iat[i] and _up(g, i):
        return min(90, 40 + 3 * int(g.sq_run.iat[i])), f"in squeeze {int(g.sq_run.iat[i])} days, uptrend"
    return 0, ""


def base_signal(g, i, ctx):
    hi, lo = g.hi20_prev.iat[i], g.lo20_prev.iat[i]
    if not np.isfinite(hi) or (hi - lo) / g.close.iat[i] > 0.08:
        return None
    if g.close.iat[i] > hi and g.volume.iat[i] > 2 * g.vol20.iat[i - 1] and g.close.iat[i] > g.sma200.iat[i]:
        return {"order": "open", "stop_rule": ("ref", (hi + lo) / 2), "why": f"broke {round((hi-lo)/g.close.iat[i]*100,1)}% 20-day base on {g.volume.iat[i]/g.vol20.iat[i-1]:.1f}x volume"}
    return None


def base_near(g, i, ctx):
    hi, lo = g.hi20_prev.iat[i], g.lo20_prev.iat[i]
    if not np.isfinite(hi) or g.close.iat[i] <= g.sma200.iat[i]:
        return 0, ""
    width = (hi - lo) / g.close.iat[i]
    gap = hi / g.close.iat[i] - 1
    if width <= 0.08 and 0 <= gap <= 0.03:
        return int(90 - gap * 1000), f"tight {width*100:.1f}% base, {gap*100:.1f}% below breakout"
    return 0, ""


def reversal_signal(g, i, ctx):
    if g.div_armed.iat[i] and g.close.iat[i] > g.high.iat[i - 1] and g.close.iat[i] > g.e20.iat[i]:
        return {"order": "open", "stop_rule": ("ref", g.lo20.iat[i] - 0.25 * g.atr.iat[i]), "why": "bullish RSI divergence confirmed"}
    return None


def reversal_near(g, i, ctx):
    if g.div_armed.iat[i]:
        return 75, "bullish RSI divergence, waiting for a close above the prior high"
    return 0, ""


def bbdip_signal(g, i, ctx):
    if g.close.iat[i] < g.sma20.iat[i] - 2 * g.sd20.iat[i] and g.close.iat[i] > g.sma200.iat[i]:
        return {"order": "limit", "limit": g.close.iat[i] - 0.5 * g.atr.iat[i], "stop_rule": ("atr", 2.5), "why": "closed below lower Bollinger band in an uptrend"}
    return None


def bbdip_near(g, i, ctx):
    if g.close.iat[i] > g.sma200.iat[i] and g.sd20.iat[i] > 0:
        z = (g.close.iat[i] - g.sma20.iat[i]) / g.sd20.iat[i]
        if z < -1.5:
            return int(60 + (-(z) - 1.5) * 60), f"{z:.1f} SD below its 20-day average"
    return 0, ""


def rsi2q_signal(g, i, ctx):
    rk = ctx["rs_rank"].get(g.attrs["sym"])
    if g.rsi2.iat[i] < 5 and g.close.iat[i] > g.sma200.iat[i] and rk is not None and rk <= 0.30:
        return {"order": "limit", "limit": g.close.iat[i] - 0.5 * g.atr.iat[i], "stop_rule": ("atr", 2.5), "why": f"RSI-2 {g.rsi2.iat[i]:.0f}, strength rank top {rk*100:.0f}%"}
    return None


def rsi2q_near(g, i, ctx):
    rk = ctx["rs_rank"].get(g.attrs["sym"])
    if rk is not None and rk <= 0.30 and g.close.iat[i] > g.sma200.iat[i] and g.rsi2.iat[i] < 20:
        return int(80 - g.rsi2.iat[i] * 2), f"RSI-2 {g.rsi2.iat[i]:.0f}, strong stock"
    return 0, ""


def relmom_signal(g, i, ctx):
    rk = ctx["rs_rank"].get(g.attrs["sym"])
    if rk is None or rk > 0.10 or not ctx["nifty_up"] or ctx["breadth"] < 0.5:
        return None
    if g.e20.iat[i] > g.e50.iat[i] and g.low.iat[i] <= g.e20.iat[i] < g.close.iat[i]:
        return {"order": "open", "stop_rule": ("atr", 2.0), "why": f"top {rk*100:.0f}% strength, pulled back to 20 EMA"}
    return None


def relmom_near(g, i, ctx):
    rk = ctx["rs_rank"].get(g.attrs["sym"])
    if rk is not None and rk <= 0.10 and g.e20.iat[i] > g.e50.iat[i]:
        d = g.close.iat[i] / g.e20.iat[i] - 1
        return max(0, int(85 - d * 1000)), f"top {rk*100:.0f}% strength, {d*100:.1f}% above 20 EMA"
    return 0, ""


def relmom_exit(g, i, ctx):
    rk = ctx["rs_rank"].get(g.attrs["sym"], 1)
    return g.close.iat[i] < g.e50.iat[i] or rk > 0.30


def brk52_signal(g, i, ctx):
    if g.close.iat[i] > g.hi250_prev.iat[i] and g.volume.iat[i] > 1.5 * g.vol20.iat[i - 1]:
        return {"order": "open", "stop_rule": ("atr", 2.0), "why": "closed at a 52-week high on volume"}
    return None


def brk52_near(g, i, ctx):
    gap = g.hi250_prev.iat[i] / g.close.iat[i] - 1
    if 0 <= gap <= 0.03:
        return int(80 - gap * 1000), f"{gap*100:.1f}% below its 52-week high"
    return 0, ""


def pullback_signal(g, i, ctx):
    up = g.close.iat[i] > g.sma50.iat[i] > g.sma200.iat[i] and g.e20.iat[i] > g.e50.iat[i]
    touch = g.low.iloc[max(0, i - 2):i + 1].min() <= g.e50.iat[i] * 1.01 and g.close.iat[i] > g.e50.iat[i]
    if up and touch and g.close.iat[i] > g.high.iat[i - 1]:
        return {"order": "open", "stop_rule": ("ref", g.low.iloc[i - 4:i + 1].min() - 0.25 * g.atr.iat[i]), "why": "uptrend dip to 50 EMA, resumed"}
    return None


def pullback_near(g, i, ctx):
    if g.close.iat[i] > g.sma50.iat[i] > g.sma200.iat[i]:
        d = g.close.iat[i] / g.e50.iat[i] - 1
        if 0 <= d <= 0.03:
            return int(80 - d * 1000), f"{d*100:.1f}% above 50 EMA in an uptrend"
    return 0, ""


STRATEGIES = {
    "STRAT_04_VOL_SQZ":      {"name": "Volatility squeeze (v4)", "status": "paper", "signal": sqz_signal, "near": sqz_near, "exit": TREND_EXIT},
    "STRAT_04B_VOL_SQZ_V5":  {"name": "Volatility squeeze v5", "status": "paper", "signal": lambda g, i, c: sqz_signal(g, i, c, v5=True), "near": sqz_near, "exit": TREND_EXIT},
    "STRAT_07_BASE_BREAKOUT": {"name": "Base breakout", "status": "paper", "signal": base_signal, "near": base_near, "exit": TREND_EXIT},
    "STRAT_08_REVERSAL":     {"name": "RSI divergence reversal", "status": "paper", "signal": reversal_signal, "near": reversal_near, "exit": TREND_EXIT},
    "STRAT_09_BB_DIP":       {"name": "Bollinger dip (limit entry)", "status": "paper", "signal": bbdip_signal, "near": bbdip_near, "exit": {"max_days": 7, "exit_on_up_close": True}},
    "STRAT_11_RSI2_QUALITY": {"name": "RSI-2 dip in strong stocks", "status": "paper", "signal": rsi2q_signal, "near": rsi2q_near, "exit": {"max_days": 7, "exit_on_up_close": True}},
    "STRAT_03_REL_MOM":      {"name": "Relative-strength pullback", "status": "paper_switch", "signal": relmom_signal, "near": relmom_near, "exit": {"max_days": 40}, "exit_fn": relmom_exit, "switch": {"lookback_days": 126, "min_pf": 1.2, "min_trades": 5}},
    "STRAT_05_BREAKOUT52":   {"name": "52-week-high breakout", "status": "paper_watch", "signal": brk52_signal, "near": brk52_near, "exit": {"be_at": 1.0, "trail_mult": 3.0, "max_days": 60}},
    "STRAT_06_PULLBACK":     {"name": "50 EMA pullback", "status": "paper_watch", "signal": pullback_signal, "near": pullback_near, "exit": TREND_EXIT},
}


def make_stop(g, i, entry, rule):
    a = g.atr.iat[i]
    if rule == "smart":
        s = g.swing_low10.iat[i] - 0.1 * a
        return min(max(s, entry - 2.5 * a), entry - 1.0 * a)
    kind, val = rule
    if kind == "ref":
        return val
    if kind == "atr":
        return entry - val * a
    raise ValueError(rule)


class ContextTable:
    """Market context for every day, computed once: 60-day strength rank vs NIFTY, NIFTY > its 200-day
    average (as of that close) and breadth (share of stocks above their 200-day average)."""
    def __init__(self, bars: dict[str, pd.DataFrame]):
        closes = pd.DataFrame({s: g.close for s, g in bars.items()}).sort_index().ffill()
        stocks = closes.drop(columns=[c for c in ("NIFTY", "NIFTYBEES", "JUNIORBEES", "GOLDBEES", "LIQUIDBEES") if c in closes])
        ret = closes / closes.shift(60) - 1
        rel = ret[stocks.columns].sub(ret["NIFTY"], axis=0)
        self.rank = rel.rank(axis=1, ascending=False, pct=True)
        self.nifty_up = closes["NIFTY"] > closes["NIFTY"].rolling(200).mean()
        self.breadth = (stocks > stocks.rolling(200).mean()).sum(axis=1) / stocks.notna().sum(axis=1)
        self._c = {}

    def get(self, day, default=None):
        day = pd.Timestamp(day)
        if day not in self.rank.index:
            return default
        if day not in self._c:
            self._c[day] = {"rs_rank": self.rank.loc[day].dropna().to_dict(), "nifty_up": bool(self.nifty_up.loc[day]),
                            "breadth": float(self.breadth.loc[day])}
        return self._c[day]

    def __contains__(self, day):
        return pd.Timestamp(day) in self.rank.index

    def __getitem__(self, day):
        return self.get(day)


def market_context(bars: dict[str, pd.DataFrame], day) -> dict:
    """Context known at the close of `day`: 60-day strength rank vs NIFTY, NIFTY trend, breadth."""
    closes = pd.DataFrame({s: g.close for s, g in bars.items()}).loc[:day]
    ret = closes.iloc[-1] / closes.iloc[-61] - 1 if len(closes) > 61 else closes.iloc[-1] * np.nan
    rel = (ret - ret.get("NIFTY", np.nan)).drop(labels=["NIFTY"], errors="ignore")
    rank = rel.rank(ascending=False, pct=True).to_dict()
    n = closes["NIFTY"] if "NIFTY" in closes else None
    nifty_up = bool(n is not None and len(n) > 200 and n.iloc[-1] > n.iloc[-200:].mean())
    st = closes.drop(columns=["NIFTY"], errors="ignore")
    breadth = float((st.iloc[-1] > st.iloc[-200:].mean()).mean()) if len(st) > 200 else 0.0
    return {"rs_rank": rank, "nifty_up": nifty_up, "breadth": breadth}

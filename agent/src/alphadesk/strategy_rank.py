"""Strategy ranker for the screener's strategy picker.

Pick a strategy and every stock in the chosen list is ranked by it:
  score 100 = buy idea today (the strategy's entry fired on the last close)
  1-99      = setting up (how close it is to firing, with a plain reason)
Each strategy carries its research: how it works, profit factor by test period and a verdict.
Rules and numbers come from the Nov 2026 NSE backtests (daily data 2015-2026, tuned on 2016-21,
chosen on 2022-24, checked on 2025-26; Zerodha delivery charges and 0.05% slippage).

Long-only, daily bars, paper only: nothing here places orders.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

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


def make_stop(g: pd.DataFrame, i: int, entry: float, rule) -> float:
    a = g.atr.iat[i]
    if rule == "smart":
        s = g.swing_low10.iat[i] - 0.1 * a
        return min(max(s, entry - 2.5 * a), entry - 1.0 * a)
    kind, val = rule
    if kind == "ref":
        return float(val)
    if kind == "atr":
        return float(entry - val * a)
    raise ValueError(rule)


RESEARCH: dict[str, Any] = {
 "as_of": "2026-11-30",
 "method": "Daily NSE data for ~95 large caps, 2015 to Nov 2026. Rules tuned on 2016-21, chosen on 2022-24, then checked on 2025-26. Costs: Zerodha delivery charges + 0.05% slippage per side. Sizing: 1% risk, 25% position cap, max 3 open. PF = profit factor (above 1 = made money after costs). Universe is today's large caps, so stocks that left the index are missing and results are somewhat flattered.",
 "strategies": {
  "STRAT_04_VOL_SQZ": {
   "status": "paper",
   "how": "Bollinger Bands squeeze inside Keltner Channels for 6+ days, then release with rising momentum, stock in an uptrend. Buy next open, stop at the 20-day average, breakeven at +1R, then 3x ATR trailing stop, 40 days max.",
   "pf": {
    "2016-21": 1.16,
    "2022-24": 1.26,
    "2025-26": 1.23
   },
   "trades": {
    "2016-21": 191,
    "2022-24": 99,
    "2025-26": 44
   },
   "verdict": "Passed every period. Core strategy.",
   "weak_spot": "Edge is modest (PF ~1.2); needs many trades to show."
  },
  "STRAT_04B_VOL_SQZ_V5": {
   "status": "paper",
   "how": "Squeeze v4 plus: signal day must close in the top 30% of its range; stop below the 10-day swing low (1-2.5 ATR).",
   "pf": {
    "2016-21": 1.96,
    "2022-24": 2.24,
    "2025-26": 1.0
   },
   "trades": {
    "2016-21": 116,
    "2022-24": 60,
    "2025-26": 30
   },
   "verdict": "Much better through 2024, breakeven in 2025-26. Running beside v4 to see which holds up.",
   "weak_spot": "Improvement didn't carry into 2025-26."
  },
  "STRAT_07_BASE_BREAKOUT": {
   "status": "paper",
   "how": "Prior 20-day range is 8% of price or less; close above it on 2x normal volume, above the 200-day average. Stop at the middle of the base; breakeven at +1R, 3x ATR trail.",
   "pf": {
    "2016-21": 1.17,
    "2022-24": 1.67,
    "2025-26": 1.47
   },
   "trades": {
    "2016-21": 131,
    "2022-24": 74,
    "2025-26": 46
   },
   "verdict": "Passed every period.",
   "weak_spot": "Breakouts fail often; win rate is low, profits come from a few big winners."
  },
  "STRAT_08_REVERSAL": {
   "status": "paper",
   "how": "New 20-day low with RSI(14) making a higher low under 40 (bullish divergence); within 5 days a close above the prior high and the 20 EMA. Stop below the 20-day low.",
   "pf": {
    "2016-21": 1.89,
    "2022-24": 1.95,
    "2025-26": 1.08
   },
   "trades": {
    "2016-21": 77,
    "2022-24": 42,
    "2025-26": 36
   },
   "verdict": "Passed, but only just in 2025-26 with a small sample.",
   "weak_spot": "Few trades; 2025-26 edge is thin."
  },
  "STRAT_09_BB_DIP": {
   "status": "paper",
   "how": "Close below the lower Bollinger band while above the 200-day average. Next day, limit buy 0.5 ATR below that close (skipped if not filled). Stop 2.5 ATR; sell on the first close above the prior day's high, 7 days max.",
   "pf": {
    "2016-21": 1.15,
    "2022-24": 1.03,
    "2025-26": 1.15
   },
   "trades": {
    "2016-21": 336,
    "2022-24": 191,
    "2025-26": 119
   },
   "verdict": "Fixed on 30 Nov: the limit-order entry turned a loser into a small winner in every period.",
   "weak_spot": "Thin edge; sensitive to fill quality."
  },
  "STRAT_11_RSI2_QUALITY": {
   "status": "paper",
   "how": "RSI(2) under 5, stock above its 200-day average and in the top 30% for 60-day strength vs NIFTY. Limit buy 0.5 ATR below the close; stop 2.5 ATR; sell on the first close above the prior high, 7 days max.",
   "pf": {
    "2016-21": 1.44,
    "2022-24": 1.22,
    "2025-26": 1.25
   },
   "trades": {
    "2016-21": 255,
    "2022-24": 119,
    "2025-26": 89
   },
   "verdict": "Fixed on 30 Nov: the quality filter plus limit entry passed every period.",
   "weak_spot": "Mean reversion can lose fast in a sharp market fall."
  },
  "STRAT_03_REL_MOM": {
   "status": "paper_switch",
   "how": "Top 10% for 60-day strength vs NIFTY, EMA20 above EMA50, pullback that touches the 20 EMA and closes above it; NIFTY above its 200-day average and at least half the market above theirs. Stop 2 ATR; exit on a close below the 50 EMA or when strength rank falls out of the top 30%. Track-record switch: only trades while its own last 6 months of signals have PF 1.2 or better.",
   "pf": {
    "2016-21": 1.64,
    "2022-24": 2.71,
    "2025-26": 1.67
   },
   "trades": {
    "2016-21": 105,
    "2022-24": 50,
    "2025-26": 14
   },
   "verdict": "The switch kept it out of most of the 2025-26 slump. Very small 2025-26 sample.",
   "weak_spot": "Without the switch it lost in 2025-26 (PF 0.56)."
  },
  "STRAT_05_BREAKOUT52": {
   "status": "paper_watch",
   "how": "Close above the prior 52-week high on 1.5x volume. Stop 2 ATR; breakeven at +1R, 3x ATR trail, 60 days max.",
   "pf": {
    "2016-21": 1.29,
    "2022-24": 1.45,
    "2025-26": 0.63
   },
   "trades": {
    "2016-21": 161,
    "2022-24": 85,
    "2025-26": 55
   },
   "verdict": "Watch only: lost in 2025-26; market filters and the track-record switch didn't fix it.",
   "weak_spot": "Momentum regime broke in 2025-26."
  },
  "STRAT_06_PULLBACK": {
   "status": "paper_watch",
   "how": "Strong uptrend (close > 50-day > 200-day, EMA20 > EMA50); dip to within 1% of the 50 EMA, then a close above the prior high. Stop below the 5-day low.",
   "pf": {
    "2016-21": 1.14,
    "2022-24": 1.69,
    "2025-26": 0.97
   },
   "trades": {
    "2016-21": 229,
    "2022-24": 106,
    "2025-26": 69
   },
   "verdict": "Watch only: breakeven in 2025-26.",
   "weak_spot": "Pullbacks in a weakening market keep falling."
  },
  "STRAT_02_ETF_ROTATION": {
   "status": "paper",
   "how": "Last trading day of each month: hold whichever of NIFTYBEES, JUNIORBEES or GOLDBEES has the best 3-month return, if positive and above its 200-day average; otherwise LIQUIDBEES.",
   "pf": {},
   "trades": {},
   "extra": {
    "2016-21": "Sharpe 1.12, ~16%/yr",
    "2022-24": "Sharpe 1.29, ~17%/yr",
    "2025-26": "+82% (mostly gold)"
   },
   "verdict": "Passed. Allocation strategy, not stock picks.",
   "weak_spot": "2025-26 result came mostly from the gold rally; max drawdown -24%."
  }
 }
}

BENCHMARKS = ("NIFTYBEES",)
_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()
TTL_S = 30 * 60


def catalog() -> list[dict[str, Any]]:
    out = []
    for sid, cfg in STRATEGIES.items():
        res = RESEARCH["strategies"].get(sid, {})
        out.append({"id": sid, "name": cfg["name"], "status": cfg["status"], "pf": res.get("pf", {}),
                    "trades": res.get("trades", {}), "verdict": res.get("verdict"), "how": res.get("how"),
                    "weak_spot": res.get("weak_spot")})
    return out


def context(prepped: dict[str, pd.DataFrame], bench: pd.DataFrame | None, day) -> dict[str, Any]:
    """60-day strength rank vs the benchmark, benchmark trend and breadth, as of `day`."""
    closes = pd.DataFrame({s: g.close for s, g in prepped.items()}).loc[:day].ffill()
    if bench is not None and len(bench) > 200:
        b = bench.close.loc[:day]
    else:  # no NIFTY proxy loaded: equal-weight index of the list itself
        b = (closes / closes.iloc[0]).mean(axis=1)
    if len(closes) <= 61:
        return {"rs_rank": {}, "nifty_up": False, "breadth": 0.0, "benchmark": "none"}
    ret = closes.iloc[-1] / closes.iloc[-61] - 1
    bret = float(b.iloc[-1] / b.iloc[-61] - 1)
    rank = (ret - bret).rank(ascending=False, pct=True).dropna().to_dict()
    nifty_up = bool(len(b) > 200 and b.iloc[-1] > b.iloc[-200:].mean())
    breadth = float((closes.iloc[-1] > closes.iloc[-200:].mean()).mean()) if len(closes) > 200 else 0.0
    return {"rs_rank": rank, "nifty_up": nifty_up, "breadth": breadth,
            "benchmark": "NIFTYBEES" if bench is not None else "equal-weight list"}


def prepare(bars: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], pd.DataFrame | None]:
    """Indicators for every stock once; split off the benchmark ETF if it was loaded."""
    bench = None
    prepped: dict[str, pd.DataFrame] = {}
    for sym, df in bars.items():
        if df is None or len(df) < 260:
            continue
        g = prep(df.astype(float))
        g.attrs["sym"] = sym
        if sym in BENCHMARKS:
            bench = g
        else:
            prepped[sym] = g
    return prepped, bench


def rank(strategy_id: str, bars: dict[str, pd.DataFrame] | None = None, meta: dict[str, dict[str, str]] | None = None,
         prepared: tuple[dict[str, pd.DataFrame], pd.DataFrame | None] | None = None) -> dict[str, Any]:
    if strategy_id not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy_id!r}")
    cfg = STRATEGIES[strategy_id]
    meta = meta or {}
    prepped, bench = prepared if prepared is not None else prepare(bars or {})
    if not prepped:
        return {"strategy": strategy_id, "as_of": None, "ideas": [], "counts": {"buy": 0, "setting_up": 0}}
    day = max(g.index[-1] for g in prepped.values())
    ctx = context(prepped, bench, day)
    rows = []
    for sym, g in prepped.items():
        if g.index[-1] != day:
            continue  # stale symbol (holiday / data gap)
        i = len(g) - 1
        close = float(g.close.iat[i])
        base = {"symbol": sym, "name": meta.get(sym, {}).get("name", sym), "industry": meta.get(sym, {}).get("industry", ""),
                "close": round(close, 2)}
        try:
            plan = cfg["signal"](g, i, ctx)
            if plan:
                entry = float(plan.get("limit", close))
                stop = make_stop(g, i, entry, plan["stop_rule"])
                risk = entry - stop
                if not np.isfinite(stop) or risk <= 0:
                    continue
                rows.append({**base, "score": 100, "signal": "Buy idea", "reason": plan["why"],
                             "entry_type": "limit" if plan["order"] == "limit" else "next open",
                             "entry": round(entry, 2), "stop": round(stop, 2), "risk_per_share": round(risk, 2),
                             "target_2r": round(entry + 2 * risk, 2)})
                continue
            sc, why = cfg["near"](g, i, ctx)
            if sc > 0:
                rows.append({**base, "score": int(min(99, sc)), "signal": "Setting up", "reason": why})
        except Exception as exc:  # noqa: BLE001
            logger.info("strategy rank %s %s: %s", strategy_id, sym, exc)
    rows.sort(key=lambda r: (-r["score"], ctx["rs_rank"].get(r["symbol"], 1)))
    res = RESEARCH["strategies"].get(strategy_id, {})
    return {"strategy": strategy_id, "name": cfg["name"], "status": cfg["status"], "as_of": str(pd.Timestamp(day).date()),
            "research": res, "method": RESEARCH["method"], "market": {k: v for k, v in ctx.items() if k != "rs_rank"},
            "scanned": len(prepped), "ideas": rows,
            "counts": {"buy": sum(r["score"] == 100 for r in rows), "setting_up": sum(0 < r["score"] < 100 for r in rows)}}


_PREP: dict[str, tuple[float, Any]] = {}


def rank_universe(strategy_id: str, universe: str) -> dict[str, Any]:
    """Rank a desk stock list by one strategy, using the NSE price store (cached 30 minutes)."""
    if strategy_id not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy_id!r}")
    key = (strategy_id, universe)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < TTL_S:
            return hit[1]
        prep_hit = _PREP.get(universe)
    from src.alphadesk.index_lists import members

    mem = members(universe)
    meta = {m["symbol"]: m for m in mem}
    if prep_hit and time.time() - prep_hit[0] < TTL_S:
        prepared = prep_hit[1]
    else:
        from src.alphadesk import strategies

        bars = strategies.load_bars([m["symbol"] for m in mem] + list(BENCHMARKS), years=2)
        prepared = prepare(bars)
        with _LOCK:
            _PREP[universe] = (time.time(), prepared)
    out = rank(strategy_id, meta=meta, prepared=prepared)
    out["universe"] = universe
    with _LOCK:
        _CACHE[key] = (time.time(), out)
    return out

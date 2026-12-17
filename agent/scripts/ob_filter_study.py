"""Order block filter study (17 Dec 2026): do the filters that outside tests liked fix the daily NSE result?

Usage (from agent/): python3 -I scripts/ob_filter_study.py DATA_DIR OUT_DIR

Rules were fixed before the run. Longs only (shorts failed the first study and need futures).
Same universe, period, costs, fills and portfolio as scripts/ob_study.py.

Filters on the daily blocks:
* sweep: the leg's lowest low (block candle to the break) took out the lowest low of the 20 sessions before the
  block candle, then price broke the swing high (a "liquidity sweep" before the break).
* gap: the leg from the block candle to the break holds a bullish fair value gap (some bar's low above the
  high two bars earlier).
* sweep_gap: both.
Weekly blocks: the same detector on weekly candles (known at the week's last session), weekly ATR for stops,
orders live for 25 sessions.
Exits: the three desk profiles (1.5R fixed, 2.5R breakeven, 4R trail; 20 sessions, 60 for weekly) and pure time
exits with the stop kept (5, 10, 20 sessions; 20, 40, 60 for weekly).
Each run is compared with random levels built from the same filtered blocks (3 seeds) and Nifty 200 buy-and-hold.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_study as S  # noqa: E402  (reads DATA/OUT from argv)
from src.alphadesk import order_blocks as OB  # noqa: E402

SWEEP_LOOKBACK = 20
SEEDS = 3
NO_TARGET = 1e6


def sweep_ok(lo, j, i):
    prior = lo[max(j - SWEEP_LOOKBACK, 0):j]
    return len(prior) >= SWEEP_LOOKBACK // 2 and np.isfinite(prior).all() and np.nanmin(lo[j:i + 1]) < prior.min()


def gap_ok(h, lo, j, i):
    return any(lo[k] > h[k - 2] for k in range(max(j + 2, 2), i + 1) if np.isfinite(lo[k]) and np.isfinite(h[k - 2]))


def tag_daily(D, blocks):
    h, lo = D["h"], D["l"]
    out = {"all": [], "sweep": [], "gap": [], "sweep_gap": []}
    for j, b in blocks:
        s, g = sweep_ok(lo[:, j], b.candle, b.formed), gap_ok(h[:, j], lo[:, j], b.candle, b.formed)
        out["all"].append((j, b))
        if s:
            out["sweep"].append((j, b))
        if g:
            out["gap"].append((j, b))
        if s and g:
            out["sweep_gap"].append((j, b))
    return out


def weekly(D, dates):
    """Weekly blocks mapped to the daily index, and a daily array of weekly ATR."""
    wk = pd.Series(np.arange(len(dates)), index=dates).groupby(dates.to_period("W-FRI"))
    last = wk.max().to_numpy()       # daily index of each week's last session
    first = wk.min().to_numpy()
    n_w, n_s = len(last), D["c"].shape[1]
    wo = D["o"][first]
    wc = D["c"][last]
    wh = np.vstack([np.nanmax(D["h"][f:l + 1], axis=0) if np.isfinite(D["h"][f:l + 1]).any() else np.full(n_s, np.nan)
                    for f, l in zip(first, last)])
    wl = np.vstack([np.nanmin(D["l"][f:l + 1], axis=0) if np.isfinite(D["l"][f:l + 1]).any() else np.full(n_s, np.nan)
                    for f, l in zip(first, last)])
    a_d = np.full_like(D["c"], np.nan)
    blocks = []
    for j in range(n_s):
        aw = OB.atr(wh[:, j], wl[:, j], wc[:, j])
        for w in range(n_w):
            a_d[last[w]:(last[w + 1] if w + 1 < n_w else len(dates)), j] = aw[w]
        for b in OB.find_blocks(wo[:, j], wh[:, j], wl[:, j], wc[:, j], aw):
            if b.side == "LONG":
                blocks.append((j, OB.Block("LONG", int(last[b.formed]), int(last[b.candle]), b.top, b.bottom, b.impulse_atr)))
    return blocks, a_d


def run(D, dates, blocks, target_r, plan, max_bars, pending):
    S.MAX_BARS, OB.PENDING_BARS = max_bars, pending
    eq, tr = S.simulate(D, dates, blocks, "LONG", target_r, plan, 0.00125)
    return S.summarise(eq, tr)


def main():
    S.OUT.mkdir(parents=True, exist_ok=True)
    P, idx = S.load()
    dates = P["Close"].index
    D = S.prepare(P, idx)
    longs = S.real_blocks(D)["LONG"]
    sets = tag_daily(D, longs)
    wblocks, a_w = weekly(D, dates)
    Dw = dict(D, a=a_w)
    print("blocks", {k: len(v) for k, v in sets.items()}, "weekly", len(wblocks), flush=True)
    b = idx[idx.index >= S.START]
    yrs = (b.index[-1] - b.index[0]).days / 365.25
    res = {"period": [S.START, str(dates[-1].date())],
           "benchmark_cagr_pct": round(((b.iloc[-1] / b.iloc[0]) ** (1 / yrs) - 1) * 100, 2),
           "block_counts": {**{k: len(v) for k, v in sets.items()}, "weekly": len(wblocks)}, "runs": []}
    daily_exits = [("1.5R fixed", 1.5, "fixed", 20), ("2.5R breakeven", 2.5, "breakeven", 20), ("4R trail", 4.0, "trail", 20),
                   ("time 5", NO_TARGET, "fixed", 5), ("time 10", NO_TARGET, "fixed", 10), ("time 20", NO_TARGET, "fixed", 20)]
    weekly_exits = [("1.5R fixed", 1.5, "fixed", 60), ("2.5R breakeven", 2.5, "breakeven", 60), ("4R trail", 4.0, "trail", 60),
                    ("time 20", NO_TARGET, "fixed", 20), ("time 40", NO_TARGET, "fixed", 40), ("time 60", NO_TARGET, "fixed", 60)]
    groups = [(name, D, bl, daily_exits, 10) for name, bl in sets.items()] + [("weekly", Dw, wblocks, weekly_exits, 25)]
    for name, DD, bl, exits, pending in groups:
        placebos = [S.placebo_blocks(DD, bl, "LONG", seed) for seed in range(SEEDS)]
        for label, tr_, plan, mb in exits:
            real = run(DD, dates, bl, tr_, plan, mb, pending)
            rnd = [run(DD, dates, pl, tr_, plan, mb, pending) for pl in placebos]
            row = {"blocks": name, "exit": label, **{k: real.get(k) for k in
                   ("cagr_pct", "max_dd_pct", "trades", "win_rate_pct", "avg_trade_pct", "avg_r", "profit_factor",
                    "cagr_first_half_pct", "cagr_second_half_pct")},
                   "random_cagr_pct": round(float(np.mean([r["cagr_pct"] for r in rnd])), 2),
                   "random_avg_trade_pct": round(float(np.mean([r.get("avg_trade_pct", np.nan) for r in rnd])), 3),
                   "random_seeds_cagr_pct": [r["cagr_pct"] for r in rnd], "yearly_pct": real.get("yearly_pct")}
            res["runs"].append(row)
            print(json.dumps({k: row[k] for k in ("blocks", "exit", "cagr_pct", "max_dd_pct", "trades", "win_rate_pct",
                                                  "avg_trade_pct", "profit_factor", "random_cagr_pct")}), flush=True)
            (S.OUT / "filter_results.json").write_text(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()

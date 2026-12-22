"""Order block suggestion ranking study (22 Dec 2026): does the Setups ranking pick ideas that work?

Usage (from agent/): python3 -I scripts/ob_rank_study.py DATA_DIR OUT_DIR

Rebuilds the Order blocks page's Setups list (order_block_desk.xray_row) at every NSE close from 2013 to the
last bar, in the end-of-day view: today's clean move (board score), the waiting order block on the same side
nearest the price, closeness to it, and the price checks (trend, index, near, strong break, sweep, gap).
Futures OI and the ban list have no history here and are left out.

Each setup is scored two ways:
* plan_r: follow the page's plan from the next session: limit at the block edge while the block is still waiting
  (10 sessions from formation), stop 0.2 ATR past the far edge, out at TP2 (2R), the stop or after 10 sessions;
  R after 0.25% round-trip cost. Unfilled = 0 R.
* fwd5: the stock's move in the setup's direction from the next open to the close 5 sessions later, less 0.25%.

Universe: point-in-time top 200 NSE stocks by traded value (as in the other order block studies).
Ranking ideas are chosen on 2013-2019 only and then checked on 2020-2026.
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

COST_RT = 0.0025
HOLD = 10
TOP = 5
SPLIT = "2020-01-01"


def wilder_rsi(C, n=14):
    d = C.diff()
    up, dn = d.clip(lower=0), (-d).clip(lower=0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + au / ad.replace(0, np.nan))


def block_life(o, h, lo, c, a, b):
    """(stop, risk, fill day, fill price, last day the block is still waiting at a close)."""
    lv = OB.levels(b, a[b.formed], 1.0)
    if lv is None:
        return None
    sgn = 1 if b.side == "LONG" else -1
    n = len(c)
    last_wait = min(b.formed + OB.PENDING_BARS, n - 1)
    fill_t = fill_px = None
    for t in range(b.formed + 1, min(b.formed + OB.PENDING_BARS, n - 1) + 1):
        if not np.isfinite(o[t]):
            continue
        px = OB.fill(b, o[t], h[t], lo[t], lv["stop"])
        if px is not None:
            fill_t, fill_px = t, px
            last_wait = t - 1
            break
        if (c[t] - b.far) * sgn < 0:
            last_wait = t - 1
            break
    return lv["stop"], lv["risk"], fill_t, fill_px, last_wait


def trade_r(o, h, lo, c, side, entry, stop, risk, t0):
    """R of a filled plan: stop checked first in a bar, 2R target, out at the close after HOLD sessions."""
    sgn = 1 if side == "LONG" else -1
    tgt = entry + sgn * 2 * risk
    n = len(c)
    if ((lo[t0] if sgn == 1 else h[t0]) - stop) * sgn <= 0:
        px = stop
    else:
        px = None
        for t in range(t0 + 1, min(t0 + HOLD, n - 1) + 1):
            if not np.isfinite(o[t]):
                continue
            if (o[t] - stop) * sgn <= 0:
                px = o[t]; break
            if (o[t] - tgt) * sgn >= 0:
                px = o[t]; break
            if ((lo[t] if sgn == 1 else h[t]) - stop) * sgn <= 0:
                px = stop; break
            if ((h[t] if sgn == 1 else lo[t]) - tgt) * sgn >= 0:
                px = tgt; break
        if px is None:
            k = min(t0 + HOLD, n - 1)
            px = c[k] if np.isfinite(c[k]) else entry
    return (sgn * (px - entry) - COST_RT * entry) / risk


def build(P, idx):
    D = S.prepare(P, idx)
    o, h, lo, c, a, uni, score = D["o"], D["h"], D["l"], D["c"], D["a"], D["uni"], D["score"]
    C, V = P["Close"], P["Volume"]
    dates = C.index
    sma200 = C.rolling(200, min_periods=200).mean().to_numpy()
    idx_up = (idx > idx.rolling(200, min_periods=200).mean()).to_numpy()
    rsi = wilder_rsi(C).to_numpy()
    er = (C.diff(10).abs() / C.diff().abs().rolling(10).sum()).to_numpy()
    relv = (V / V.shift(1).rolling(20, min_periods=15).mean()).to_numpy()
    ret20 = C.pct_change(20).to_numpy()
    iret20 = idx.pct_change(20).to_numpy()
    hi52 = P["High"].rolling(250, min_periods=200).max().to_numpy()
    t0 = int(np.searchsorted(dates, pd.Timestamp(S.START)))
    rows = []
    for j in range(c.shape[1]):
        oj, hj, lj, cj, aj = o[:, j], h[:, j], lo[:, j], c[:, j], a[:, j]
        waiting = {"LONG": [], "SHORT": []}  # per day lists built from block lives
        lives = []
        for b in OB.find_blocks(oj, hj, lj, cj, aj):
            life = block_life(oj, hj, lj, cj, aj, b)
            if life is None:
                continue
            stop, risk, ft, fpx, lw = life
            if lw < b.formed:
                continue
            r = trade_r(oj, hj, lj, cj, b.side, fpx, stop, risk, ft) if ft is not None else None
            lives.append((b, stop, risk, ft, r, lw))
        by_day: dict[int, list] = {}
        for lf in lives:
            b, lw = lf[0], lf[5]
            for t in range(max(b.formed, t0), lw + 1):
                by_day.setdefault(t, []).append(lf)
        for t, cand in by_day.items():
            if t + HOLD >= len(dates) or not uni[t, j]:
                continue
            sc = score[t, j]
            if not np.isfinite(sc) or sc == 0 or not np.isfinite(aj[t]) or aj[t] <= 0:
                continue
            side = "LONG" if sc > 0 else "SHORT"
            same = [x for x in cand if x[0].side == side]
            if not same:
                continue
            b, stop, risk, ft, r, _ = min(same, key=lambda x: abs(cj[t] - x[0].edge))
            inside = b.bottom <= cj[t] <= b.top
            dist = 0.0 if inside else abs(cj[t] - b.edge) / aj[t]
            prox = max(0.0, 1 - dist / 3.0)
            sgn = 1 if side == "LONG" else -1
            fwd = sgn * (cj[t + 5] / oj[t + 1] - 1) - COST_RT if np.isfinite(oj[t + 1]) and np.isfinite(cj[t + 5]) else np.nan
            trend_al = None if not np.isfinite(sma200[t, j]) else ((cj[t] > sma200[t, j]) == (side == "LONG"))
            sw = bool(_swept(hj, lj, b)) if True else False
            gp = bool(_gapped(hj, lj, b))
            rows.append({
                "t": t, "j": j, "date": dates[t], "side": side, "score": abs(sc), "prox": prox, "dist": dist,
                "impulse": b.impulse_atr, "sweep": sw, "gap": gp, "sweep_gap": sw and gp,
                "trend": trend_al, "index": bool(idx_up[t]) == (side == "LONG"), "near": dist <= 0.5,
                "strong": b.impulse_atr >= 2.5, "clean": abs(sc) >= 1.0,
                "rsi": rsi[t, j], "er": er[t, j], "relv": relv[t, j], "atr_pct": aj[t] / cj[t] * 100,
                "rs20": (ret20[t, j] - iret20[t]) * sgn if np.isfinite(ret20[t, j]) and np.isfinite(iret20[t]) else np.nan,
                "from_hi": (cj[t] / hi52[t, j] - 1) * 100 if np.isfinite(hi52[t, j]) else np.nan,
                "age": t - b.formed, "risk_atr": risk / aj[t],
                "filled": (ft is not None and ft > t), "plan_r": (r if (ft is not None and ft > t) else 0.0), "fwd5": fwd,
            })
    df = pd.DataFrame(rows)
    df["rank_now"] = df["score"] * (0.55 + 0.45 * df["prox"])
    checks = ["clean", "trend", "index", "near", "strong", "sweep_gap"]
    df["conviction"] = df[checks].astype(float).mean(axis=1)
    return df


def _swept(h, lo, b):
    from src.alphadesk.order_block_desk import swept
    return swept(h, lo, b)


def _gapped(h, lo, b):
    from src.alphadesk.order_block_desk import gapped
    return gapped(h, lo, b)


def topn(df, key, n=TOP, asc=False):
    d = df.sort_values(["date", key], ascending=[True, asc])
    return d.groupby("date").head(n)


def stats(d):
    if not len(d):
        return {"n": 0}
    days = d.groupby("date")[["plan_r", "fwd5"]].mean()
    return {"n": int(len(d)), "days": int(len(days)), "fill_pct": round(float(d["filled"].mean() * 100), 1),
            "plan_r": round(float(d["plan_r"].mean()), 3),
            "plan_r_filled": round(float(d.loc[d["filled"], "plan_r"].mean()), 3) if d["filled"].any() else None,
            "fwd5_pct": round(float(d["fwd5"].mean() * 100), 3),
            "fwd5_t": round(float(days["fwd5"].mean() / days["fwd5"].std() * np.sqrt(len(days))), 2) if len(days) > 2 else None}


def ic(df, feat, out):
    """Mean daily Spearman correlation between a feature and an outcome, with its t-stat."""
    vals = []
    for _, g in df.groupby("date"):
        g = g[[feat, out]].dropna()
        if len(g) >= 5 and g[feat].nunique() > 1:
            vals.append(g[feat].rank().corr(g[out].rank()))
    v = np.array(vals)
    return {"ic": round(float(v.mean()), 4), "t": round(float(v.mean() / v.std() * np.sqrt(len(v))), 2), "days": len(v)} if len(v) > 2 else None


def main():
    S.OUT.mkdir(parents=True, exist_ok=True)
    P, idx = S.load()
    df = build(P, idx)
    df.to_pickle(S.OUT / "setups.pkl")
    print("setups", len(df), df["side"].value_counts().to_dict(), flush=True)
    res = {"setups": int(len(df)), "by_side": {}}
    feats = ["score", "prox", "dist", "impulse", "rsi", "er", "relv", "atr_pct", "rs20", "from_hi", "age", "risk_atr",
             "rank_now", "conviction"]
    bools = ["clean", "trend", "index", "near", "strong", "sweep", "gap", "sweep_gap"]
    for side in ("LONG", "SHORT"):
        d = df[df["side"] == side]
        out = {}
        for half, dd in (("2013_2019", d[d["date"] < SPLIT]), ("2020_2026", d[d["date"] >= SPLIT])):
            h = {"all": stats(dd), "top5_rank_now": stats(topn(dd, "rank_now")), "top5_score": stats(topn(dd, "score")),
                 "top5_prox": stats(topn(dd, "prox")), "top5_conviction": stats(topn(dd, "conviction"))}
            h["ic"] = {f: {o: ic(dd, f, o) for o in ("plan_r", "fwd5")} for f in feats}
            h["flags"] = {f: {"with": stats(dd[dd[f] == True]), "without": stats(dd[dd[f] == False])} for f in bools}  # noqa: E712
            out[half] = h
            print(side, half, json.dumps({k: h[k] for k in ("all", "top5_rank_now", "top5_score", "top5_prox", "top5_conviction")}), flush=True)
        res["by_side"][side] = out
    (S.OUT / "rank_results.json").write_text(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()

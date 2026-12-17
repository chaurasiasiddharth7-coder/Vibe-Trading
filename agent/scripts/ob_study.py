"""Order block study: three payoff profiles on the same entry, against random levels and buy-and-hold.

Usage (from the repo's agent/ folder): python3 -I scripts/ob_study.py DATA_DIR OUT_DIR
DATA_DIR is a checkout of https://github.com/BennyThadikaran/eod2_data (NSE bhavcopy, split/bonus adjusted).

Same setup as the 15 Dec 2026 swing study (scripts/swing_study_*.py): point-in-time top 200 NSE equities by
60-day median traded value (price >= 20, >= 260 sessions of history), 1 Jan 2013 to the last bar, Rs 10 lakh,
10 equal slots, 0.125% a side (and a double-cost run). Order blocks, levels and fills come from
src/alphadesk/order_blocks.py, exits copy the paper ledger's walk (board_paper.walk_trade): stop checked before
target inside a bar, gaps fill at the open, 20-session limit. On the fill bar only the stop is checked.

Controls:
* random levels: for every real block, a fake zone of the same side, width and distance from the close (in
  ATR), placed on a random day when the same stock passes the same filters. Five seeds.
* Nifty 200 buy-and-hold (price index, no dividends).
Also a test of the liquidity board's score on its own (top 5 clean risers/fallers at the close, next-open entry).
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.alphadesk import order_blocks as OB  # noqa: E402

DATA, OUT = Path(sys.argv[1]), Path(sys.argv[2])
START, LOAD_FROM = "2013-01-01", "2010-06-01"
TOP_N, SLOTS, MAX_BARS = 200, 10, 20
PLANS = {"fixed": (None, None), "breakeven": (1.0, None), "trail": (None, 1.5)}  # board_paper.EXIT_PLANS


def load():
    m = json.load(open(DATA / "isin_symbol_map.json"))["sym2isin"]
    syms = {s.lower() for s, isin in m.items() if isin.startswith("INE")}
    frames = {}
    for f in (DATA / "daily").glob("*.csv"):
        if f.stem not in syms:
            continue
        df = pd.read_csv(f, usecols=["Date", "Open", "High", "Low", "Close", "Volume", "Series"])
        df = df[(df["Series"].isin(["EQ", "BE"])) & (df["Date"] >= LOAD_FROM)]
        if len(df) < 300:
            continue
        df = df.drop_duplicates("Date").set_index(pd.to_datetime(df["Date"]))
        frames[f.stem.upper()] = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    idx = pd.read_csv(DATA / "daily" / "nifty 200.csv", usecols=["Date", "Close"])
    idx = idx.set_index(pd.to_datetime(idx["Date"]))["Close"].astype(float)
    dates = idx.index[idx.index >= LOAD_FROM]
    panel = {k: pd.DataFrame({s: d[k] for s, d in frames.items()}).reindex(dates) for k in ["Open", "High", "Low", "Close", "Volume"]}
    return panel, idx.reindex(dates)


def prepare(P, idx):
    O, H, L, C, V = (P[k] for k in ["Open", "High", "Low", "Close", "Volume"])
    tv = (C * V).rolling(60, min_periods=40).median()
    elig = (C.notna().cumsum() >= 260) & (C >= 20) & tv.notna()
    uni = (tv.where(elig).rank(axis=1, ascending=False) <= TOP_N).to_numpy()
    sma200 = C.rolling(200, min_periods=200).mean().to_numpy()
    idx_up = (idx > idx.rolling(200, min_periods=200).mean()).to_numpy()
    idx_dn = (idx < idx.rolling(200, min_periods=200).mean()).to_numpy()
    o, h, lo, c = (x.to_numpy() for x in (O, H, L, C))
    a = np.column_stack([OB.atr(h[:, j], lo[:, j], c[:, j]) for j in range(c.shape[1])])
    rng_pct = ((H - L) / O * 100).shift(1).rolling(OB.RANGE_SESSIONS, min_periods=OB.RANGE_SESSIONS // 2).mean().to_numpy()
    up, dn, mv = h - o, o - lo, c - o
    score = np.where((mv > 0) & (up > OB.CLEAN_RATIO * dn), mv / o * 100 / rng_pct,
                     np.where((mv < 0) & (dn > OB.CLEAN_RATIO * up), mv / o * 100 / rng_pct, 0.0))
    long_ok = uni & (c > sma200) & idx_up[:, None]
    short_ok = uni & (c < sma200) & idx_dn[:, None]
    return {"o": o, "h": h, "l": lo, "c": c, "a": a, "uni": uni, "score": score, "ok": {"LONG": long_ok, "SHORT": short_ok}}


def real_blocks(D):
    out = {"LONG": [], "SHORT": []}
    for j in range(D["c"].shape[1]):
        for b in OB.find_blocks(D["o"][:, j], D["h"][:, j], D["l"][:, j], D["c"][:, j], D["a"][:, j]):
            out[b.side].append((j, b))
    return out


def placebo_blocks(D, blocks, side, seed):
    rng = random.Random(seed)
    ok, c, a = D["ok"][side], D["c"], D["a"]
    pools: dict[int, np.ndarray] = {}
    out = []
    sgn = 1 if side == "LONG" else -1
    for j, b in blocks:
        f = b.formed
        if not ok[f, j] or not np.isfinite(a[f, j]):
            continue
        if j not in pools:
            pools[j] = np.flatnonzero(ok[:, j] & np.isfinite(a[:, j]))
        if len(pools[j]) == 0:
            continue
        r = int(pools[j][rng.randrange(len(pools[j]))])
        edge_d = (c[f, j] - b.edge) * sgn / a[f, j]
        width = (b.top - b.bottom) / a[f, j]
        edge = c[r, j] - sgn * edge_d * a[r, j]
        top, bottom = (edge, edge - width * a[r, j]) if side == "LONG" else (edge + width * a[r, j], edge)
        out.append((j, OB.Block(side, r, r, float(top), float(bottom), b.impulse_atr)))
    return out


def simulate(D, dates, blocks, side, target_r, plan, cost_side, board_min=None):
    """Portfolio run. Returns (equity frame, trades frame)."""
    o, h, lo, c, a, ok, score = D["o"], D["h"], D["l"], D["c"], D["a"], D["ok"][side], D["score"]
    sgn = 1 if side == "LONG" else -1
    be_r, trail_atr = PLANS[plan]
    by_day: dict[int, list] = {}
    for j, b in blocks:
        f = b.formed
        if not ok[f, j] or not np.isfinite(a[f, j]):
            continue
        if board_min is not None and not (score[f, j] * sgn >= board_min):
            continue
        lv = OB.levels(b, float(a[f, j]), target_r)
        if lv:
            by_day.setdefault(f, []).append((j, b, lv))
    t0 = int(np.searchsorted(dates, pd.Timestamp(START)))
    cash, pos, orders, curve, trades = 1_000_000.0, {}, {}, [], []

    def close(j, p, t, px, why):
        nonlocal cash
        q = p["qty"]
        if sgn == 1:
            cash += q * px * (1 - cost_side)
        else:  # short: the slot's money comes back plus (entry - exit) per share, less the exit cost
            cash += q * p["entry"] + q * (p["entry"] - px) - q * px * cost_side
        net = (sgn * (px - p["entry"]) - cost_side * (p["entry"] + px)) / p["entry"]
        trades.append({"sym": j, "entry_date": str(dates[p["t"]].date()), "exit_date": str(dates[t].date()),
                       "entry": p["entry"], "exit": float(px), "why": why, "days": t - p["t"] + 1,
                       "net_pct": net * 100, "r": (sgn * (px - p["entry"]) - cost_side * (p["entry"] + px)) / p["risk"]})

    for t in range(len(dates)):
        # new blocks become pending orders (newest replaces older one on the same stock)
        for j, b, lv in by_day.get(t - 1, []) if t >= 1 else []:
            orders[j] = (b, lv, t - 1)
        if t < t0:
            continue
        # 1) exits on day t
        for j in list(pos):
            p = pos[j]
            hi, low, op = h[t, j], lo[t, j], o[t, j]
            if not np.isfinite(op):
                if t - p["t"] > 60 or t == len(dates) - 1:
                    close(j, p, t, p["last"], "no_data"); del pos[j]
                continue
            p["n"] += 1
            ls, tg = p["stop"], p["target"]
            px = why = None
            if (op - ls) * sgn <= 0:
                px, why = op, "stop_gap"
            elif (op - tg) * sgn >= 0:
                px, why = op, "target_gap"
            elif ((low if sgn == 1 else hi) - ls) * sgn <= 0:
                px, why = ls, ("stop" if ls == p["stop0"] else "trail")
            elif ((hi if sgn == 1 else low) - tg) * sgn >= 0:
                px, why = tg, "target"
            elif p["n"] >= MAX_BARS:
                px, why = c[t, j], "time"
            if px is not None:
                close(j, p, t, px, why); del pos[j]; continue
            p["last"] = c[t, j]
            p["best"] = max(p["best"], hi) if sgn == 1 else min(p["best"], low)
            cand = p["stop0"]
            if be_r is not None and (p["best"] - p["entry"]) * sgn >= be_r * p["risk"]:
                cand = p["entry"]
            if trail_atr is not None:
                tr = p["best"] - sgn * trail_atr * p["atr"]
                cand = max(cand, tr) if sgn == 1 else min(cand, tr)
            p["stop"] = max(p["stop"], cand) if sgn == 1 else min(p["stop"], cand)
        # 2) limit fills on day t
        eq_prev = curve[-1][1] if curve else cash
        cands = []
        for j, (b, lv, f) in list(orders.items()):
            if t - f > OB.PENDING_BARS:
                del orders[j]; continue
            if j in pos or not np.isfinite(o[t, j]):
                continue
            px = OB.fill(b, o[t, j], h[t, j], lo[t, j], lv["stop"])
            if px is not None:
                cands.append((-b.impulse_atr, j, px, b, lv))
            elif (c[t, j] - b.far) * sgn < 0 or (o[t, j] - lv["stop"]) * sgn <= 0:
                del orders[j]  # closed through the block or gapped past the stop: setup gone
        for _, j, px, b, lv in sorted(cands, key=lambda x: x[0]):
            del orders[j]
            if len(pos) >= SLOTS:
                continue
            alloc = min(eq_prev / SLOTS, cash)
            if alloc < 1000:
                continue
            risk = (px - lv["stop"]) * sgn
            if risk <= 0:
                continue
            qty = alloc / (px * (1 + cost_side))
            cash -= alloc
            p = {"qty": qty, "entry": float(px), "stop": lv["stop"], "stop0": lv["stop"], "risk": risk,
                 "target": px + sgn * target_r * risk, "t": t, "n": 0, "cost": alloc, "best": float(px),
                 "atr": float(a[b.formed, j]), "last": c[t, j]}
            if ((lo[t, j] if sgn == 1 else h[t, j]) - p["stop"]) * sgn <= 0:  # same-bar stop, worst case
                close(j, p, t, p["stop"], "stop_same_day"); continue
            pos[j] = p
        mtm = sum(p["qty"] * p["last"] if sgn == 1 else p["cost"] + p["qty"] * (p["entry"] - p["last"]) for p in pos.values())
        curve.append((dates[t], cash + mtm, len(pos)))
    eq = pd.DataFrame(curve, columns=["date", "equity", "positions"]).set_index("date")
    return eq, pd.DataFrame(trades)


def summarise(eq, tr):
    e = eq["equity"]
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    out = {"cagr_pct": round(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, 2),
           "max_dd_pct": round(float((e / e.cummax() - 1).min() * 100), 1), "trades": int(len(tr))}
    if len(tr):
        w, l_ = tr.loc[tr["net_pct"] > 0, "net_pct"].sum(), -tr.loc[tr["net_pct"] <= 0, "net_pct"].sum()
        mid = e.index[len(e) // 2]
        out.update({"win_rate_pct": round(float((tr["net_pct"] > 0).mean() * 100), 1),
                    "avg_trade_pct": round(float(tr["net_pct"].mean()), 3), "avg_r": round(float(tr["r"].mean()), 3),
                    "profit_factor": round(float(w / l_), 2) if l_ else None, "avg_days": round(float(tr["days"].mean()), 1),
                    "avg_positions": round(float(eq["positions"].mean()), 2),
                    "cagr_first_half_pct": round(((e[:mid].iloc[-1] / e.iloc[0]) ** (365.25 / (mid - e.index[0]).days) - 1) * 100, 2),
                    "cagr_second_half_pct": round(((e.iloc[-1] / e[mid:].iloc[0]) ** (365.25 / (e.index[-1] - mid).days) - 1) * 100, 2),
                    "exit_reasons": tr["why"].value_counts().to_dict()})
        ye = e.resample("YE").last()
        yearly = ye.pct_change()
        yearly.iloc[0] = ye.iloc[0] / e.iloc[0] - 1
        out["yearly_pct"] = {str(k.year): round(v * 100, 1) for k, v in yearly.items()}
    return out


def board_test(D, dates):
    """Top 5 clean risers (fallers) at each close, bought (shorted) at the next open, out at the close 1 or 5
    sessions later; compared with the average universe stock over the same days. 0.125% a side."""
    o, c, uni, score = D["o"], D["c"], D["uni"], D["score"]
    t0 = int(np.searchsorted(dates, pd.Timestamp(START)))
    res = {}
    for side, sgn in (("bullish", 1), ("bearish", -1)):
        for hold in (1, 5):
            pick, base = [], []
            for t in range(t0, len(dates) - hold - 1):
                s = np.where(uni[t] & np.isfinite(score[t]) & (score[t] * sgn > 0), score[t] * sgn, -np.inf)
                top = [j for j in np.argsort(-s)[:5] if np.isfinite(s[j])]
                ent, ex = o[t + 1], c[t + hold]
                r = sgn * (ex / ent - 1) * 100 - 0.25
                m = uni[t] & np.isfinite(r)
                if not m.any():
                    continue
                pick.extend(r[j] for j in top if np.isfinite(r[j]))
                base.append(float(np.nanmean(r[m])))
            res[f"{side}_hold{hold}"] = {"trades": len(pick), "avg_net_pct": round(float(np.mean(pick)), 3),
                                         "win_rate_pct": round(float(np.mean(np.array(pick) > 0) * 100), 1),
                                         "avg_universe_stock_net_pct": round(float(np.mean(base)), 3)}
    return res


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    P, idx = load()
    dates = P["Close"].index
    syms = list(P["Close"].columns)
    print("loaded", P["Close"].shape, flush=True)
    D = prepare(P, idx)
    blocks = real_blocks(D)
    print("blocks", {k: len(v) for k, v in blocks.items()}, flush=True)
    b = idx[idx.index >= START]
    yrs = (b.index[-1] - b.index[0]).days / 365.25
    results = {"period": [START, str(dates[-1].date())],
               "benchmark": {"name": "NIFTY 200 price index", "cagr_pct": round(((b.iloc[-1] / b.iloc[0]) ** (1 / yrs) - 1) * 100, 2),
                             "max_dd_pct": round(float((b / b.cummax() - 1).min() * 100), 1)},
               "board": board_test(D, dates), "runs": []}
    print(json.dumps(results["board"]), flush=True)
    placebos = {s: [placebo_blocks(D, blocks[s], s, seed) for seed in range(5)] for s in ("LONG", "SHORT")}
    for side in ("LONG", "SHORT"):
        for pid, prof in OB.PROFILES.items():
            row = {"profile": pid, "side": side}
            for label, bl, cost, bm in (("base", blocks[side], 0.00125, None), ("double_costs", blocks[side], 0.0025, None),
                                       ("board_filter", blocks[side], 0.00125, 1.0)):
                eq, tr = simulate(D, dates, bl, side, prof["target_r"], prof["plan"], cost, bm)
                row[label] = summarise(eq, tr)
                if label == "base":
                    tr["sym"] = tr["sym"].map(lambda j: syms[j]) if len(tr) else tr.get("sym")
                    tr.to_csv(OUT / f"{pid}_{side.lower()}_trades.csv", index=False)
                    eq.to_csv(OUT / f"{pid}_{side.lower()}_equity.csv")
            rnd = [summarise(*simulate(D, dates, pl, side, prof["target_r"], prof["plan"], 0.00125)) for pl in placebos[side]]
            row["random_levels"] = {k: round(float(np.mean([r[k] for r in rnd if k in r])), 3)
                                    for k in ("cagr_pct", "max_dd_pct", "trades", "win_rate_pct", "avg_trade_pct", "avg_r", "profit_factor")}
            row["random_levels"]["seeds_cagr_pct"] = [r["cagr_pct"] for r in rnd]
            results["runs"].append(row)
            print(json.dumps({"profile": pid, "side": side, **{k: row["base"].get(k) for k in ("cagr_pct", "max_dd_pct", "trades", "win_rate_pct", "avg_r", "profit_factor")},
                              "double": row["double_costs"]["cagr_pct"], "board": row["board_filter"]["cagr_pct"],
                              "random": row["random_levels"]["cagr_pct"], "random_r": row["random_levels"]["avg_r"]}), flush=True)
    (OUT / "results.json").write_text(json.dumps(results, indent=1, default=str))


if __name__ == "__main__":
    main()

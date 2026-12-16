"""Portfolio backtest of three NSE swing strategies on daily bars (eod2_data, bonus/split adjusted).

Usage: python3 -I swing_bt.py DATA_DIR OUT_DIR

Universe on each date: top 200 NSE equities by 60-day median traded value (close x volume), with at least
260 sessions of history and price >= 20. Chosen from prices only on or before that date, so it does not use
today's index list. Stocks delisted for over a year are missing from the data (residual survivorship bias).

Fills: signals at a close, entries at the next open (NR7: buy-stop at the setup high). Costs per side are
COST_SIDE of trade value. Stops inside a bar fill at the stop, or at the open if the open gapped through.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(sys.argv[1])
OUT = Path(sys.argv[2])
START, END = "2013-01-01", "2026-12-04"
LOAD_FROM = "2010-06-01"
TOP_N = 200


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
    dates = idx.index[(idx.index >= LOAD_FROM) & (idx.index <= END)]
    panel = {k: pd.DataFrame({s: d[k] for s, d in frames.items()}).reindex(dates) for k in ["Open", "High", "Low", "Close", "Volume"]}
    return panel, idx.reindex(dates)


def rsi(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def features(P, idx):
    O, H, L, C, V = (P[k] for k in ["Open", "High", "Low", "Close", "Volume"])
    tv = (C * V).rolling(60, min_periods=40).median()
    hist = C.notna().cumsum()
    elig = (hist >= 260) & (C >= 20) & tv.notna()
    rank = tv.where(elig).rank(axis=1, ascending=False)
    uni = rank <= TOP_N
    pc = C.shift(1)
    tr =np.maximum(np.maximum(H - L, (H - pc).abs()), (L - pc).abs())
    F = {
        "uni": uni,
        "sma200": C.rolling(200, min_periods=200).mean(),
        "sma50": C.rolling(50, min_periods=50).mean(),
        "sma5": C.rolling(5, min_periods=5).mean(),
        "ema20": C.ewm(span=20, adjust=False, min_periods=20).mean(),
        "rsi2": rsi(C, 2),
        "atr14": tr.rolling(14, min_periods=14).mean(),
        "hi252": C.shift(1).rolling(252, min_periods=252).max(),
        "vol20": V.shift(1).rolling(20, min_periods=20).mean(),
        "ret63": C / C.shift(63) - 1,
        "rng": H - L,
    }
    F["rs_top"] = F["ret63"].where(uni).rank(axis=1, pct=True) >= 0.8
    F["nr7"] = F["rng"] <= F["rng"].rolling(7, min_periods=7).min()
    F["inside"] = (H < H.shift(1)) & (L > L.shift(1))
    F["idx_up"] = idx > idx.rolling(200, min_periods=200).mean()
    return F


# --- signal definitions: return (bool frame of setups at close, score frame: lower = preferred) ---------

def sig_rsi2(P, F, level=10):
    C = P["Close"]
    s = F["uni"] & (C > F["sma200"]) & (F["rsi2"] < level)
    return s, F["rsi2"]


def sig_breakout(P, F):
    C, V = P["Close"], P["Volume"]
    s = F["uni"] & F["rs_top"] & (C > F["hi252"]) & (V >= 1.5 * F["vol20"])
    s = s.mul(F["idx_up"], axis=0).astype(bool)
    return s, -F["ret63"]


def sig_nr7(P, F):
    C = P["Close"]
    s = F["uni"] & F["nr7"] & F["inside"] & (C > F["sma50"])
    return s, F["rng"] / F["atr14"]


def run(name, P, F, sig, score, slots, cost_side, rules):
    O, H, L, C = (P[k].to_numpy() for k in ["Open", "High", "Low", "Close"])
    dates = P["Close"].index
    cols = list(P["Close"].columns)
    S = sig.to_numpy(dtype=bool)
    SC = score.to_numpy()
    sma5, ema20, atr = F["sma5"].to_numpy(), F["ema20"].to_numpy(), F["atr14"].to_numpy()
    t0 = int(np.searchsorted(dates, pd.Timestamp(START)))
    cash, eq_curve, trades, pos = 1_000_000.0, [], [], {}
    for t in range(t0, len(dates)):
        # 1) exits that happen during day t
        for j in list(pos):
            p = pos[j]
            o, h, lo, c = O[t, j], H[t, j], L[t, j], C[t, j]
            if np.isnan(o):
                if t == len(dates) - 1 or p["held"] > 60:  # stopped trading: close at last price
                    px, why = p["last"], "no_data"
                else:
                    continue
            elif p.get("exit_open"):
                px, why = o, p["exit_open"]
            elif o <= p["stop"]:
                px, why = o, "stop_gap"
            elif lo <= p["stop"]:
                px, why = p["stop"], "stop"
            else:
                px = None
            if px is None:
                p["held"] += 1
                p["last"] = c
                if p["held"] >= rules["max_hold"]:
                    px, why = c, "time"
                else:
                    continue
            val = p["qty"] * px
            cash += val * (1 - cost_side)
            net = (px * (1 - cost_side)) / (p["entry"] * (1 + cost_side)) - 1
            trades.append({"sym": cols[j], "entry_date": p["date"], "exit_date": str(dates[t].date()),
                           "entry": p["entry"], "exit": float(px), "net_pct": net * 100,
                           "gross_pct": (px / p["entry"] - 1) * 100, "why": why, "days": p["held"] + 1,
                           "pnl": val * (1 - cost_side) - p["cost"]})
            del pos[j]
        # 2) entries at day t from setups at t-1
        equity_prev = eq_curve[-1][1] if eq_curve else cash
        free = slots - len(pos)
        if free > 0 and t > 0:
            cand = np.flatnonzero(S[t - 1])
            cand = [j for j in cand if j not in pos and not np.isnan(O[t, j])]
            cand.sort(key=lambda j: SC[t - 1, j] if not np.isnan(SC[t - 1, j]) else 1e9)
            for j in cand:
                if free <= 0:
                    break
                o, h, lo, c = O[t, j], H[t, j], L[t, j], C[t, j]
                if rules["kind"] == "nr7":
                    trig = H[t - 1, j]
                    if o > trig:
                        entry = o
                    elif h >= trig:
                        entry = trig
                    else:
                        continue  # buy-stop not triggered
                    stop = L[t - 1, j]
                else:
                    entry = o
                    if rules.get("stop_pct") == 0:
                        stop = 0.0  # no stop
                    elif "stop_pct" in rules:
                        stop = entry * (1 - rules["stop_pct"] / 100)
                    else:
                        stop = entry - rules["stop_atr"] * atr[t - 1, j]
                if not (entry > 0 and stop < entry):
                    continue
                alloc = min(equity_prev / slots, cash)
                if alloc < 1000:
                    break
                qty = alloc / (entry * (1 + cost_side))
                cash -= alloc
                p = {"qty": qty, "entry": float(entry), "stop": float(stop), "date": str(dates[t].date()),
                     "held": 0, "cost": alloc, "last": c}
                free -= 1
                # same-day stop (worst case: assume the low came after the entry)
                same_day_hit = lo <= stop
                if rules.get("sameday") == "best" and entry != o:
                    same_day_hit = c <= stop  # optimistic: the low came before the breakout
                if same_day_hit:
                    px = stop
                    val = qty * px
                    cash += val * (1 - cost_side)
                    net = (px * (1 - cost_side)) / (entry * (1 + cost_side)) - 1
                    trades.append({"sym": cols[j], "entry_date": p["date"], "exit_date": p["date"], "entry": float(entry),
                                   "exit": float(px), "net_pct": net * 100, "gross_pct": (px / entry - 1) * 100,
                                   "why": "stop_same_day", "days": 1, "pnl": val * (1 - cost_side) - alloc})
                    continue
                p["held"] = 1
                if p["held"] >= rules["max_hold"]:
                    val = qty * c
                    cash += val * (1 - cost_side)
                    net = (c * (1 - cost_side)) / (entry * (1 + cost_side)) - 1
                    trades.append({"sym": cols[j], "entry_date": p["date"], "exit_date": p["date"], "entry": float(entry),
                                   "exit": float(c), "net_pct": net * 100, "gross_pct": (c / entry - 1) * 100,
                                   "why": "time", "days": 1, "pnl": val * (1 - cost_side) - alloc})
                    continue
                pos[j] = p
        # 3) after the close: exit-at-next-open flags
        for j, p in pos.items():
            c = C[t, j]
            if np.isnan(c):
                continue
            p["last"] = c
            if rules["kind"] == "rsi2" and c > sma5[t, j]:
                p["exit_open"] = "close_above_sma5"
            if rules["kind"] == "breakout" and c < ema20[t, j]:
                p["exit_open"] = "close_below_ema20"
        mtm = sum(p["qty"] * p["last"] for p in pos.values())
        eq_curve.append((dates[t], cash + mtm, len(pos)))
    eq = pd.DataFrame(eq_curve, columns=["date", "equity", "positions"]).set_index("date")
    return eq, pd.DataFrame(trades)


def summarise(name, eq, tr, idx):
    e = eq["equity"]
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    cagr = (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1
    dd = (e / e.cummax() - 1).min()
    daily = e.pct_change().dropna()
    sharpe = daily.mean() / daily.std() * np.sqrt(250) if daily.std() > 0 else np.nan
    wins = tr["pnl"][tr["pnl"] > 0].sum()
    losses = -tr["pnl"][tr["pnl"] <= 0].sum()
    yearly = e.resample("YE").last().pct_change()
    yearly.iloc[0] = e.resample("YE").last().iloc[0] / e.iloc[0] - 1
    mid = e.index[len(e) // 2]
    h1 = (e[:mid].iloc[-1] / e.iloc[0]) ** (1 / ((mid - e.index[0]).days / 365.25)) - 1
    h2 = (e.iloc[-1] / e[mid:].iloc[0]) ** (1 / ((e.index[-1] - mid).days / 365.25)) - 1
    return {
        "strategy": name, "from": str(e.index[0].date()), "to": str(e.index[-1].date()),
        "cagr_pct": round(cagr * 100, 2), "max_dd_pct": round(dd * 100, 1), "sharpe": round(float(sharpe), 2),
        "trades": int(len(tr)), "win_rate_pct": round(float((tr["net_pct"] > 0).mean() * 100), 1),
        "avg_trade_pct": round(float(tr["net_pct"].mean()), 3), "profit_factor": round(float(wins / losses), 2) if losses else None,
        "avg_days": round(float(tr["days"].mean()), 1), "avg_positions": round(float(eq["positions"].mean()), 2),
        "cagr_first_half_pct": round(h1 * 100, 2), "cagr_second_half_pct": round(h2 * 100, 2),
        "yearly_pct": {str(k.year): round(v * 100, 1) for k, v in yearly.items()},
        "exit_reasons": tr["why"].value_counts().to_dict(),
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    P, idx = load()
    print("symbols loaded", P["Close"].shape, flush=True)
    F = features(P, idx)
    b = idx[idx.index >= START]
    yrs = (b.index[-1] - b.index[0]).days / 365.25
    bench = {"strategy": "NIFTY 200 index (price only, no dividends)", "cagr_pct": round(((b.iloc[-1] / b.iloc[0]) ** (1 / yrs) - 1) * 100, 2),
             "max_dd_pct": round(float((b / b.cummax() - 1).min() * 100), 1),
             "yearly_pct": {str(k.year): round(v * 100, 1) for k, v in b.resample("YE").last().pct_change().dropna().items()}}
    setups = {
        "rsi2_pullback": (sig_rsi2(P, F), 5, {"kind": "rsi2", "stop_pct": 5, "max_hold": 10}),
        "rsi2_pullback_nostop": (sig_rsi2(P, F), 5, {"kind": "rsi2", "stop_pct": 0, "max_hold": 10}),
        "breakout_52w": (sig_breakout(P, F), 10, {"kind": "breakout", "stop_atr": 2, "max_hold": 20}),
        "nr7_inside": (sig_nr7(P, F), 5, {"kind": "nr7", "max_hold": 5}),
        "nr7_inside_optimistic": (sig_nr7(P, F), 5, {"kind": "nr7", "max_hold": 5, "sameday": "best"}),
    }
    results = {"benchmark": bench, "runs": []}
    for name, ((s, sc), slots, rules) in setups.items():
        for label, cost in (("base", 0.00125), ("double_costs", 0.0025)):
            eq, tr = run(name, P, F, s, sc, slots, cost, rules)
            r = summarise(name, eq, tr, idx)
            r["costs"] = label
            results["runs"].append(r)
            print(json.dumps({k: r[k] for k in ["strategy", "costs", "cagr_pct", "max_dd_pct", "sharpe", "trades", "win_rate_pct", "profit_factor", "avg_trade_pct", "cagr_first_half_pct", "cagr_second_half_pct"]}), flush=True)
            if label == "base":
                eq.to_csv(OUT / f"{name}_equity.csv")
                tr.to_csv(OUT / f"{name}_trades.csv", index=False)
    print(json.dumps(bench))
    (OUT / "results.json").write_text(json.dumps(results, indent=1, default=str))


if __name__ == "__main__":
    main()

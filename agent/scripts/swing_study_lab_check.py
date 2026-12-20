"""Run Vibe-Trading's own Lab backtester (strategies.backtest) on Lab-language versions of the strategies.

Usage: python3 -I lab_check.py REPO_AGENT_DIR DATA_DIR OUT_JSON
Universe: today's top 100 NSE equities by 60-day median traded value (stands in for the Lab's nifty100 list,
which also uses today's members). Ten years of daily bars, like the Lab's longest test.
"""
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, sys.argv[1])
from src.alphadesk import strategies as S  # noqa: E402

DATA = Path(sys.argv[2])
m = json.load(open(DATA / "isin_symbol_map.json"))["sym2isin"]
syms = {s.lower() for s, isin in m.items() if isin.startswith("INE")}
bars, tv = {}, {}
for f in (DATA / "daily").glob("*.csv"):
    if f.stem not in syms:
        continue
    df = pd.read_csv(f, usecols=["Date", "Open", "High", "Low", "Close", "Volume", "Series"])
    df = df[df["Series"].isin(["EQ", "BE"]) & (df["Date"] >= "2015-12-01")]
    if len(df) < 300 or df["Date"].iloc[-1] < "2026-11-01":
        continue
    df = df.drop_duplicates("Date").set_index(pd.to_datetime(df["Date"]))
    df = df[["Open", "High", "Low", "Close", "Volume"]].astype(float).rename(columns=str.lower)
    bars[f.stem.upper()] = df
    tv[f.stem.upper()] = float((df["close"] * df["volume"]).tail(60).median())
top = sorted(tv, key=tv.get, reverse=True)[:100]
bars = {s: bars[s] for s in top}

LAB = {
    "RSI(2) pullback (Lab version)": {
        "side": "LONG", "universe": "nifty100",
        "entry": [{"kind": "above_sma", "n": 200}, {"kind": "rsi_below", "n": 2, "level": 10}],
        "exit": {"stop_pct": 15, "max_hold_days": 5}},
    "52-week-high breakout (Lab version)": {
        "side": "LONG", "universe": "nifty100",
        "entry": [{"kind": "breakout_high", "n": 250}, {"kind": "volume_spike", "n": 20, "mult": 1.5},
                  {"kind": "above_sma", "n": 200}],
        "exit": {"stop_atr": 2, "trail_atr": 3, "max_hold_days": 20}},
}
out = {}
for name, raw in LAB.items():
    rules = S.clean_rules(raw)
    res = S.backtest(bars, rules)
    out[name] = {"rules": rules, "describe": S.describe(rules), "summary": res["summary"],
                 "gate": res["gate"], "robustness": {k: v for k, v in res.get("robustness", {}).items()}}
    print(name, json.dumps(res["summary"]), "GATE", res["gate"]["passed"])
    for c in res["gate"]["checks"]:
        print("   ", "PASS" if c["ok"] else "FAIL", c["label"], c.get("value"))
Path(sys.argv[3]).write_text(json.dumps(out, indent=1, default=str))

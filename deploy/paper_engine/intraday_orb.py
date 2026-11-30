"""Fetch the last ~60 days of 5-minute NSE bars (Yahoo) and test ORB v3 on them.
ORB v3 was frozen on 2022-23 data, so these weeks are genuinely unseen. Writes www/orb.html and www/api/orb.json."""
import json
import os
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "backtest"))
import engine as E    # noqa: E402
import engine2 as E2  # noqa: E402

WWW = Path(os.environ.get("VT_WWW", HERE / "www"))
DATA = Path(os.environ.get("VT_DATA", HERE / "data"))
UNIVERSE = [s for s in (HERE / "universe.txt").read_text().split() if s]


def fetch_5m():
    from concurrent.futures import ThreadPoolExecutor
    import yahoo
    def one(s):
        df = yahoo.chart(yahoo.yticker(s), "5m", "60d")
        if df.empty:
            return None
        df = df.reset_index().rename(columns={"index": "ts"})
        df["symbol"] = s
        return df[["symbol", "ts", "open", "high", "low", "close", "volume"]]
    with ThreadPoolExecutor(6) as ex:
        parts = [p for p in ex.map(one, UNIVERSE + ["NIFTY"]) if p is not None]
    b5 = pd.concat(parts, ignore_index=True)
    m = b5.ts.dt.hour * 60 + b5.ts.dt.minute
    b5 = b5[(m >= 555) & (m < 930)].copy()
    b5["volume"] = b5.volume.fillna(0)
    b5["d"] = b5.ts.dt.normalize()
    DATA.mkdir(parents=True, exist_ok=True)
    b5.to_parquet(DATA / "nse_5m.parquet", index=False)
    return b5


def main():
    b5 = fetch_5m()
    bd = b5.groupby(["symbol", "d"]).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                         close=("close", "last"), volume=("volume", "sum")).reset_index()
    # NIFTY volume is zero on Yahoo; ORB never trades the index, so this is fine
    v3 = {"range_min": 30, "align": "nifty", "trail_mult": 3.0, "be_r": 1.5, "rvol": 2.0}
    cands = E2.orb2(b5, bd, v3)
    t = E.run_portfolio(cands, set())
    m = E.metrics(t) if len(t) else {"trades": 0}
    days = b5.d.nunique()
    out = {"strategy": "STRAT_01_ORB v3", "period": f"{b5.d.min().date()} to {b5.d.max().date()}", "sessions": int(days),
           "metrics": {k: (float(v) if hasattr(v, "__float__") else v) for k, v in m.items()},
           "note": "Rules frozen on Jan 2022 - Feb 2023 data; this period is unseen. Note: RVOL needs 20 prior sessions, so the first ~20 days produce no trades."}
    (WWW / "api").mkdir(parents=True, exist_ok=True)
    (WWW / "api" / "orb.json").write_text(json.dumps(out, indent=1))
    if len(t):
        t.to_csv(DATA / "orb_trades.csv", index=False)
    rows = "".join(f"<tr><td>{k}</td><td>{v:.3f}</td></tr>" if isinstance(v, float) else f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in out["metrics"].items())
    (WWW / "orb.html").write_text(f"<!doctype html><meta charset=utf-8><title>ORB v3 test</title><body style='font:15px system-ui;margin:20px'>"
                                  f"<h1>ORB v3 on recent data</h1><p>{out['period']} ({days} sessions). {out['note']}</p><table>{rows}</table></body>")
    print(json.dumps(out["metrics"], indent=1))


if __name__ == "__main__":
    main()

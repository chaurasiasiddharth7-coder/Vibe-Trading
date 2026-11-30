"""Strategy ranker for the screener: pick a strategy, get its research and every stock ranked by that strategy.
score 100 = signal today (order goes in for the next session); 1-99 = setting up; 0 = no setup."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from core import STRATEGIES, make_stop

HERE = Path(__file__).parent
RESEARCH = json.loads((HERE / "research.json").read_text())


def rank_strategy(sid: str, prepped: dict[str, pd.DataFrame], ctx: dict, day) -> list[dict]:
    cfg = STRATEGIES[sid]
    rows = []
    for sym, g in prepped.items():
        if sym in ("NIFTY", "NIFTYBEES", "JUNIORBEES", "GOLDBEES", "LIQUIDBEES") or day not in g.index:
            continue
        i = g.index.get_loc(day)
        if i < 250:
            continue
        close = float(g.close.iat[i])
        plan = cfg["signal"](g, i, ctx)
        if plan:
            entry = plan.get("limit", close)
            stop = float(make_stop(g, i, entry, plan["stop_rule"]))
            risk = entry - stop
            rows.append({"symbol": sym, "score": 100, "signal": "Buy idea", "reason": plan["why"],
                         "entry_type": "limit" if plan["order"] == "limit" else "next open",
                         "entry": round(entry, 2), "stop": round(stop, 2), "risk_per_share": round(risk, 2),
                         "target_2r": round(entry + 2 * risk, 2), "close": round(close, 2)})
            continue
        sc, why = cfg["near"](g, i, ctx)
        if sc > 0:
            rows.append({"symbol": sym, "score": int(min(99, sc)), "signal": "Setting up", "reason": why, "close": round(close, 2)})
    rows.sort(key=lambda r: (-r["score"], ctx["rs_rank"].get(r["symbol"], 1)))
    return rows


def write_rankings(prepped, ctx, day, out_dir: Path, switch: dict | None = None):
    out_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for sid, cfg in STRATEGIES.items():
        rows = rank_strategy(sid, prepped, ctx, day)
        res = RESEARCH["strategies"].get(sid, {})
        sw = (switch or {}).get(sid)
        doc = {"strategy": sid, "name": cfg["name"], "status": cfg["status"], "as_of": str(pd.Timestamp(day).date()),
               "research": res, "switch": sw, "ideas": rows,
               "counts": {"buy": sum(r["score"] == 100 for r in rows), "setting_up": sum(0 < r["score"] < 100 for r in rows)}}
        (out_dir / f"{sid}.json").write_text(json.dumps(doc, indent=1, default=float))
        index.append({"id": sid, "name": cfg["name"], "status": cfg["status"], "pf": res.get("pf", {}),
                      "verdict": res.get("verdict"), "buy_ideas": doc["counts"]["buy"]})
    (out_dir / "index.json").write_text(json.dumps({"as_of": str(pd.Timestamp(day).date()), "method": RESEARCH["method"],
                                                     "strategies": index}, indent=1))
    return index

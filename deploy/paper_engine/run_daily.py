"""Daily job (cron 16:15 IST, Mon-Fri): load bars, run the paper broker for each new trading day,
write rankings, positions and the HTML report.
  python3 run_daily.py              normal daily run
  python3 run_daily.py --backfill 60   replay the last 60 trading days to seed the paper book
"""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path

import pandas as pd

import data
import paper
import rank
from core import STRATEGIES, ContextTable, prep

HERE = Path(__file__).parent
WWW = Path(os.environ.get("VT_WWW", HERE / "www"))
STATE = Path(os.environ.get("VT_STATE", HERE / "data" / "state.json"))


def report_html(state, ctx_day, index, meta):
    eq = state["equity"]
    rows = "".join(f"<tr><td>{html.escape(s)}</td><td>{html.escape(STRATEGIES[s]['status'] if s in STRATEGIES else 'paper')}</td>"
                   f"<td>₹{v:,.0f}</td><td>{(v/paper.SUB_EQUITY-1)*100:+.2f}%</td></tr>" for s, v in eq.items())
    pos = "".join(f"<tr><td>{html.escape(p['strategy'])}</td><td>{p['symbol']}</td><td>{p['qty']}</td><td>{p['entry']:.2f}</td>"
                  f"<td>{p['stop']:.2f}</td><td>{p['entry_day']}</td><td>{html.escape(p['why'])}</td></tr>" for p in state["positions"]) or "<tr><td colspan=7>No open positions</td></tr>"
    orders = "".join(f"<li>{html.escape(o['strategy'])} {o['symbol']} - {o['order']}{(' @ %.2f' % o['limit']) if o['order']=='limit' else ''} ({html.escape(o['why'])})</li>" for o in state["orders"]) or "<li>None</li>"
    today = state["log"][-1]["events"] if state["log"] else []
    ev = "".join(f"<li>{html.escape(e)}</li>" for e in today) or "<li>No trades today</li>"
    closed = state["closed"][-30:][::-1]
    cl = "".join(f"<tr><td>{c['exit_day']}</td><td>{html.escape(c['strategy'])}</td><td>{c['symbol']}</td><td>{c['reason']}</td><td>₹{c['pnl']:,.0f}</td><td>{c['r']:+.2f}R</td></tr>" for c in closed) or "<tr><td colspan=6>None yet</td></tr>"
    sw = "".join(f"<li>{s}: {'ON' if v['on'] else 'OFF'} (last 6m PF {v['trailing_pf'] if v['trailing_pf'] is not None else 'n/a'}, {v['trades']} shadow trades)</li>" for s, v in (state.get("switch") or {}).items())
    return f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Vibe-Trading paper report {state['last_day']}</title>
<style>body{{font:15px/1.5 system-ui;margin:20px;max-width:1000px;color:#222}}table{{border-collapse:collapse;width:100%;margin:8px 0 20px}}
td,th{{border-bottom:1px solid #ddd;padding:6px;text-align:left}}h1{{font-size:22px}}.note{{color:#666;font-size:13px}}</style></head><body>
<h1>Paper trading report - {state['last_day']}</h1>
<p class=note>PAPER ONLY - no real orders. Data: {meta.get('source')} (last bar {meta.get('last_bar')}). ₹2,00,000 per strategy.</p>
<h2>Today</h2><ul>{ev}</ul>
<h2>Orders for the next session</h2><ul>{orders}</ul>
<h2>Equity by strategy</h2><table><tr><th>Strategy</th><th>Status</th><th>Equity</th><th>Return</th></tr>{rows}</table>
<h2>Open positions</h2><table><tr><th>Strategy</th><th>Symbol</th><th>Qty</th><th>Entry</th><th>Stop</th><th>Since</th><th>Why</th></tr>{pos}</table>
<h2>Recent closed trades</h2><table><tr><th>Exit</th><th>Strategy</th><th>Symbol</th><th>Reason</th><th>P&amp;L</th><th>R</th></tr>{cl}</table>
<h2>Track-record switch</h2><ul>{sw or '<li>n/a</li>'}</ul>
<p class=note>Rankings for the screener: /api/rank/index.json and /api/rank/&lt;strategy&gt;.json</p></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=int, default=0)
    ap.add_argument("--source", default=None, help="kite | yahoo | pickle:<path>")
    a = ap.parse_args()
    if a.source and a.source.startswith("pickle:"):
        bars = pd.read_pickle(a.source.split(":", 1)[1]); meta = {"source": "pickle", "last_bar": str(max(g.index.max() for g in bars.values()).date())}
    else:
        bars = data.load_bars(source=a.source); meta = json.loads((data.CACHE / "bars_meta.json").read_text())
    prepped = {}
    for s, g in bars.items():
        gg = prep(g); gg.attrs["sym"] = s; prepped[s] = gg
    ctx_table = ContextTable(bars)
    days = sorted(prepped["NIFTY"].index)
    state = paper.load_state(STATE) if not a.backfill else paper.new_state()
    if a.backfill:
        todo = days[-a.backfill:]
    else:
        last = pd.Timestamp(state["last_day"]) if state["last_day"] else days[-2]
        todo = [d for d in days if d > last]
    for d in todo:
        state = paper.run_day(state, prepped, d, ctx_table)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, default=float))
    day = days[-1]
    index = rank.write_rankings(prepped, ctx_table.get(day), day, WWW / "api" / "rank", state.get("switch"))
    (WWW / "api").mkdir(parents=True, exist_ok=True)
    (WWW / "api" / "positions.json").write_text(json.dumps({"as_of": state["last_day"], "equity": state["equity"],
        "positions": state["positions"], "orders": state["orders"], "closed": state["closed"][-200:], "etf": state["etf"]}, indent=1, default=float))
    (WWW / "index.html").write_text(report_html(state, day, index, meta))
    (WWW / "reports").mkdir(exist_ok=True)
    (WWW / "reports" / f"{state['last_day']}.html").write_text(report_html(state, day, index, meta))
    print(f"done: {len(todo)} day(s) processed, last {state['last_day']}, open {len(state['positions'])}, orders {len(state['orders'])}")


if __name__ == "__main__":
    main()

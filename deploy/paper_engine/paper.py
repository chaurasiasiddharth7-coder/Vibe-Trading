"""Paper broker. Runs once per trading day after the close (default 16:15 IST).
Order of work for day D:
  1. fill orders placed yesterday using D's bar (market orders at the open, limit orders if the low reached them)
  2. manage open positions with D's bar (stops, trailing, targets, signal and time exits)
  3. scan D's close for new signals and queue orders for D+1, applying the shared risk rules
  4. ETF rotation on the last trading day of the month
No real orders are ever sent: there is no broker order code anywhere in this package."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from core import STRATEGIES, ContextTable, manage_step, make_stop, market_context, prep

SUB_EQUITY = 200_000.0
RISK_PCT, NOTIONAL_PCT, MAX_OPEN, DAILY_LOSS = 0.01, 0.25, 3, 0.03
SLIP = 0.0005


def charges(buy_val, sell_val):
    """Zerodha delivery: no brokerage, STT 0.1% both sides, exchange, SEBI, stamp, GST."""
    t = buy_val + sell_val
    exch = 0.0000297 * t; sebi = 0.000001 * t
    return 0.001 * t + 0.00015 * buy_val + exch + sebi + 0.18 * (exch + sebi)


def new_state():
    return {"equity": {s: SUB_EQUITY for s in STRATEGIES} | {"STRAT_02_ETF_ROTATION": SUB_EQUITY},
            "positions": [], "orders": [], "closed": [], "etf": {"hold": None, "units": 0.0, "cash": SUB_EQUITY},
            "last_day": None, "log": []}


def load_state(path: Path):
    return json.loads(path.read_text()) if path.exists() else new_state()


def _shadow_pf(strat_id, bars, ctx_cache, day, lookback_days):
    """Track-record switch: re-run the strategy's signals over the trailing window (shadow, no money) and
    measure raw R on trades that closed in the window."""
    cfg = STRATEGIES[strat_id]
    start = day - pd.Timedelta(days=lookback_days + 70)
    rs = []
    for sym, g in bars.items():
        if sym in ("NIFTY",) or "e20" not in g:
            continue
        idx = np.where((g.index >= start) & (g.index < day))[0]
        for i in idx:
            d = g.index[i]
            ctx = ctx_cache.get(d)
            if ctx is None:
                continue
            plan = cfg["signal"](g, i, ctx)
            if not plan or i + 1 >= len(g) or plan["order"] != "open":
                continue
            e = g.open.iat[i + 1]; s = make_stop(g, i, e, plan["stop_rule"])
            if not np.isfinite(s) or s >= e:
                continue
            pos = {"entry": e, "init_stop": s, "stop": s, "best": e, "bars": 0, "trailing": False, **cfg["exit"]}
            for j in range(i + 1, len(g)):
                if g.index[j] >= day:
                    break
                ex = cfg.get("exit_fn")(g, j, ctx_cache.get(g.index[j], ctx)) if cfg.get("exit_fn") else False
                closed, px, why, pos = manage_step(pos, g.iloc[j], g.iloc[j - 1], ex)
                if closed:
                    if g.index[j] >= day - pd.Timedelta(days=lookback_days):
                        rs.append((px - e) / (e - s))
                    break
    if len(rs) < cfg["switch"]["min_trades"]:
        return None, len(rs)
    w = sum(r for r in rs if r > 0); l = -sum(r for r in rs if r <= 0)
    return (w / l if l > 0 else 9.99), len(rs)


def run_day(state: dict, bars: dict[str, pd.DataFrame], day: pd.Timestamp, ctx_cache: dict | None = None) -> dict:
    day = pd.Timestamp(day).normalize()
    ctx_cache = ctx_cache if ctx_cache is not None else ContextTable(bars)
    prepped = {}
    for s, g in bars.items():
        if day in g.index:
            gg = g if "e20" in g else prep(g)
            gg.attrs["sym"] = s
            prepped[s] = gg
    ctx = ctx_cache.get(day)
    events = []
    today_pnl = {s: 0.0 for s in state["equity"]}

    # 1. fill yesterday's orders
    still = []
    for o in state["orders"]:
        g = prepped.get(o["symbol"])
        if g is None:
            still.append(o); continue
        i = g.index.get_loc(day); bar = g.iloc[i]
        if o["order"] == "limit":
            if bar.low > o["limit"]:
                events.append(f"{o['strategy']} {o['symbol']}: limit {o['limit']:.2f} not filled, cancelled"); continue
            raw = min(o["limit"], bar.open)
        else:
            raw = bar.open
        fill = raw * (1 + SLIP)
        sig_i = g.index.get_loc(pd.Timestamp(o["signal_day"]))
        stop = make_stop(g, sig_i, raw, tuple(o["stop_rule"]) if isinstance(o["stop_rule"], list) else o["stop_rule"])
        if not np.isfinite(stop) or fill - stop <= 0.005 * fill:
            events.append(f"{o['strategy']} {o['symbol']}: skipped, stop too close"); continue
        eq = state["equity"][o["strategy"]]
        qty = min(math.floor(RISK_PCT * eq / (fill - stop)), math.floor(NOTIONAL_PCT * eq / fill))
        if qty < 1:
            continue
        cfg = STRATEGIES[o["strategy"]]
        pos = {"strategy": o["strategy"], "symbol": o["symbol"], "entry_day": str(day.date()), "entry": fill, "init_stop": stop,
               "stop": stop, "best": fill, "bars": 0, "trailing": False, "qty": qty, "why": o["why"], **cfg["exit"]}
        # same-day management of the entry bar
        state["positions"].append(pos)
        events.append(f"BUY {o['strategy']} {o['symbol']} x{qty} @ {fill:.2f}, stop {stop:.2f} ({o['why']})")
    state["orders"] = still

    # 2. manage open positions
    keep = []
    for p in state["positions"]:
        g = prepped.get(p["symbol"])
        if g is None:
            keep.append(p); continue
        i = g.index.get_loc(day)
        cfg = STRATEGIES[p["strategy"]]
        ex = False
        if cfg.get("exit_fn"):
            ex = cfg["exit_fn"](g, i, ctx)
        if p.get("exit_on_up_close") and i > 0 and g.close.iat[i] > g.high.iat[i - 1] and p["bars"] >= 0:
            ex = True
        closed, px, why, p = manage_step(p, g.iloc[i], g.iloc[i - 1] if i else None, ex)
        if closed:
            sell = px * (1 - SLIP)
            gross = (sell - p["entry"]) * p["qty"]
            cost = charges(p["entry"] * p["qty"], sell * p["qty"])
            pnl = gross - cost
            state["equity"][p["strategy"]] += pnl; today_pnl[p["strategy"]] += pnl
            r = (sell - p["entry"]) / (p["entry"] - p["init_stop"])
            state["closed"].append({**{k: p[k] for k in ("strategy", "symbol", "entry_day", "entry", "init_stop", "qty", "why")},
                                    "exit_day": str(day.date()), "exit": sell, "reason": why, "pnl": round(pnl, 2), "r": round(r, 2)})
            events.append(f"SELL {p['strategy']} {p['symbol']} @ {sell:.2f} ({why}) P&L ₹{pnl:,.0f} ({r:+.2f}R)")
        else:
            keep.append(p)
    state["positions"] = keep

    # 3. new signals -> orders for tomorrow
    held = {p["symbol"] for p in state["positions"]} | {o["symbol"] for o in state["orders"]}
    switch_status = {}
    new_orders = []
    for sid, cfg in STRATEGIES.items():
        if cfg.get("switch"):
            pf, n = _shadow_pf(sid, prepped, ctx_cache, day, cfg["switch"]["lookback_days"])
            on = pf is None or pf >= cfg["switch"]["min_pf"]
            switch_status[sid] = {"on": on, "trailing_pf": pf, "trades": n}
            if not on:
                continue
        if today_pnl[sid] <= -DAILY_LOSS * state["equity"][sid]:
            continue
        open_n = sum(1 for p in state["positions"] if p["strategy"] == sid) + sum(1 for o in new_orders if o["strategy"] == sid)
        cands = []
        for sym, g in prepped.items():
            if sym == "NIFTY" or sym in ("NIFTYBEES", "JUNIORBEES", "GOLDBEES", "LIQUIDBEES"):
                continue
            i = g.index.get_loc(day)
            if i < 250:
                continue
            plan = cfg["signal"](g, i, ctx)
            if plan:
                cands.append((sym, plan, ctx["rs_rank"].get(sym, 1)))
        for sym, plan, rk in sorted(cands, key=lambda x: x[2]):   # strongest stocks first
            if open_n >= MAX_OPEN or sym in held:
                continue
            new_orders.append({"strategy": sid, "symbol": sym, "signal_day": str(day.date()), **plan})
            held.add(sym); open_n += 1
            events.append(f"ORDER for next open: {sid} {sym} ({plan['order']}{' @ %.2f' % plan['limit'] if plan['order']=='limit' else ''}) - {plan['why']}")
    state["orders"] += new_orders

    # 4. ETF rotation: last trading day of the month, switch at the close
    nxt_month = (day + pd.offsets.BDay(1)).month != day.month
    etf = state["etf"]
    px = {s: prepped[s].close.iat[prepped[s].index.get_loc(day)] for s in ("NIFTYBEES", "JUNIORBEES", "GOLDBEES") if s in prepped}
    value = etf["cash"] + (etf["units"] * px.get(etf["hold"], 0) if etf["hold"] else 0)
    if nxt_month and len(px) == 3:
        scores = {}
        for s in px:
            g = prepped[s]; i = g.index.get_loc(day)
            if i >= 200:
                m3 = g.close.iat[i] / g.close.iat[i - 63] - 1
                if m3 > 0 and g.close.iat[i] > g.sma200.iat[i]:
                    scores[s] = m3
        target = max(scores, key=scores.get) if scores else None
        if target != etf["hold"]:
            cash = value * (1 - 0.0008 * ((etf["hold"] is not None) + (target is not None)))
            etf.update({"hold": target, "units": (cash / px[target]) if target else 0.0, "cash": 0.0 if target else cash})
            events.append(f"ETF ROTATION: now holding {target or 'cash (LIQUIDBEES)'}")
        value = etf["cash"] + (etf["units"] * px.get(etf["hold"], 0) if etf["hold"] else 0)
    state["equity"]["STRAT_02_ETF_ROTATION"] = value

    state["last_day"] = str(day.date())
    state["switch"] = switch_status
    state["log"].append({"day": str(day.date()), "events": events, "equity": dict(state["equity"])})
    state["log"] = state["log"][-400:]
    return state

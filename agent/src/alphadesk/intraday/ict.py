"""Two "smart money" (ICT) day-trade setups from a Reddit post (r/Trading, Nov 2026), made mechanical so
they can be tested on NSE 5-minute bars net of NSE intraday costs.

The post trades NQ/ES futures on 1-minute charts. Here, on NSE stocks with the desk's stored 5-minute
bars, each vague phrase gets one fixed meaning (written next to the code), so a test can be repeated:

1. ``orb_fvg`` - 15-minute opening range (09:15-09:30 IST), then a breakout that leaves a fair value gap
   (FVG: three bars where the third bar's low is above the first bar's high, for a long) entirely outside
   the range. Enter at the close of the third bar. Stop at the low (long) / high (short) of the first bar
   of the gap. Target 2R when the stop is small (risk <= ``SMALL_RISK_PCT`` of the price, standing in for
   the post's "under 30 NQ points"), else 1R. First signal of the day only; no entries after 14:45; out by
   15:15. The post's "draw on liquidity" filter is not used (it isn't mechanical).

2. ``sweep_fvg`` - ERL -> IRL -> ERL. External liquidity = the previous session's high and low. Price
   sweeps one of them (trades beyond it), then displaces the other way and leaves a 30-minute FVG formed
   after the sweep. Enter when price comes back into that gap (a limit at its near edge). Stop just beyond
   the sweep's extreme. Target a fixed 2R (variant: the opposite side of the previous day's range). One
   trade a day; no entries after 14:45; out by 15:15 (the post can hold 1h/4h setups longer: this can't).

Every signal uses only bars that have closed by then. A bar that touches both the stop and the target
counts as the stop. Paper research only: nothing here places an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from src.alphadesk.intraday.costs import DEFAULT_COSTS, net_r
from src.alphadesk.intraday.rules import BAR, TICK, Day, hhmm, make_plan, to_tick, trace

OR_MINUTES = 15
NOT_AFTER = hhmm("14:45")
FLAT_BY = "15:15"
SMALL_RISK_PCT = 0.35   # NSE stand-in for "stop under 30 NQ points" (~0.14% of NQ; NSE stocks move ~1.5-2x more)
HTF_MINUTES = 30        # the post allows 30m, 1h or 4h; one session only fits a 30-minute gap
RISK_INR = 1000.0


@dataclass
class Signal:
    side: str          # long | short
    idx: int           # 5-minute bar the trade is entered on
    entry: float
    stop: float
    target_r: float | None = None
    target_price: float | None = None
    fill_inside_bar: bool = False  # limit fill during the bar (stop may be hit on the same bar)
    note: str = ""


def _fvg(h: np.ndarray, l: np.ndarray, a: int) -> str | None:
    """Gap left by bars a, a+1, a+2: 'bull' when low[a+2] > high[a], 'bear' when high[a+2] < low[a]."""
    if l[a + 2] > h[a]:
        return "bull"
    if h[a + 2] < l[a]:
        return "bear"
    return None


# --- setup 1: 15-minute ORB + FVG --------------------------------------------------------------------


def orb_fvg_signal(day: Day, small_risk_pct: float = SMALL_RISK_PCT) -> Signal | None:
    n = OR_MINUTES // BAR
    if len(day) < n + 3:
        return None
    hi, lo = float(day.h[:n].max()), float(day.l[:n].min())
    for a in range(n, len(day) - 2):
        c = a + 2
        if int(day.t[c]) + BAR > NOT_AFTER:
            return None
        kind = _fvg(day.h, day.l, a)
        if kind == "bull" and day.l[c] > hi and day.c[a + 1] > hi:
            entry, stop, side = float(day.c[c]), float(day.l[a]), "long"
        elif kind == "bear" and day.h[c] < lo and day.c[a + 1] < lo:
            entry, stop, side = float(day.c[c]), float(day.h[a]), "short"
        else:
            continue
        risk_pct = abs(entry - stop) / entry * 100
        return Signal(side, c, entry, stop, target_r=2.0 if risk_pct <= small_risk_pct else 1.0,
                      note=f"range {hi:.2f}-{lo:.2f}, gap bars {a}-{c}")
    return None


# --- setup 2: sweep of yesterday's high/low -> 30-minute FVG -> retrace ------------------------------


def _htf(day: Day, minutes: int = HTF_MINUTES) -> tuple[np.ndarray, ...]:
    k = minutes // BAR
    m = len(day) // k
    h = np.array([day.h[i * k:(i + 1) * k].max() for i in range(m)])
    l = np.array([day.l[i * k:(i + 1) * k].min() for i in range(m)])
    end = np.array([(i + 1) * k - 1 for i in range(m)])  # last 5-minute bar of each HTF bar
    return h, l, end


def sweep_fvg_signal(day: Day, prev: Day, target: str = "2R") -> Signal | None:
    pdh, pdl = float(prev.h.max()), float(prev.l.min())
    if not (pdl < float(day.o[0]) < pdh):
        return None  # opened outside yesterday's range: a gap, not a sweep
    H, L, END = _htf(day)
    k = HTF_MINUTES // BAR
    best: Signal | None = None
    for side in ("short", "long"):
        beyond = day.h > pdh if side == "short" else day.l < pdl
        if not beyond.any():
            continue
        s_idx = int(np.argmax(beyond))            # first 5-minute bar beyond yesterday's extreme
        s_htf = s_idx // k
        want = "bear" if side == "short" else "bull"
        for a in range(s_htf, len(H) - 2):
            if _fvg(H, L, a) != want:
                continue
            formed = int(END[a + 2])                # the gap is known once its third HTF bar closes
            if int(day.t[formed]) + BAR > NOT_AFTER:
                break
            if side == "short":
                edge, extreme = float(H[a + 2]), float(day.h[: formed + 1].max())   # gap bottom; sweep high
                stop = to_tick(extreme + TICK, "up")
            else:
                edge, extreme = float(L[a + 2]), float(day.l[: formed + 1].min())   # gap top; sweep low
                stop = to_tick(extreme - TICK, "down")
            for i in range(formed + 1, len(day)):
                if int(day.t[i]) + BAR > NOT_AFTER:
                    break
                touched = day.h[i] >= edge if side == "short" else day.l[i] <= edge
                if not touched:
                    continue
                o = float(day.o[i])
                gap_past = (o > edge) if side == "short" else (o < edge)
                fill = o if gap_past else edge
                if (side == "short" and fill >= stop) or (side == "long" and fill <= stop):
                    break  # opened beyond the invalidation: no trade
                tp = None
                if target == "range":
                    tp = pdl if side == "short" else pdh
                sig = Signal(side, i, fill, stop, target_r=None if tp else 2.0, target_price=tp,
                             fill_inside_bar=not gap_past, note=f"swept {'PDH' if side == 'short' else 'PDL'} "
                             f"{pdh if side == 'short' else pdl:.2f}, 30m gap edge {edge:.2f}")
                if best is None or sig.idx < best.idx:
                    best = sig
                break
            break  # only the first gap after the sweep counts
    return best


# --- pricing a signal --------------------------------------------------------------------------------


def run_signal(day: Day, sig: Signal, symbol: str, cfg=DEFAULT_COSTS) -> dict[str, Any] | None:
    """Plan (stop + target, refusing stops too tight for costs) and trace to the exit, net of costs."""
    target = f"price:{sig.target_price}" if sig.target_price else f"{sig.target_r:g}R"
    try:
        plan = make_plan(sig.side, sig.entry, 0.0, 0.0, stop=f"price:{sig.stop}", target=target, flat_by=FLAT_BY)
    except ValueError:
        return None
    sign = 1 if sig.side == "long" else -1
    if sig.fill_inside_bar and ((day.l[sig.idx] <= plan.stop) if sign == 1 else (day.h[sig.idx] >= plan.stop)):
        exit_p, reason = plan.stop, "stop"     # filled and stopped in the same bar (worst case)
    else:
        tr = trace(day, sig.idx, plan)
        exit_p, reason = tr.exit_price, ("flat" if tr.status == "open" else tr.status)
    r_gross = sign * (exit_p - plan.entry) / plan.risk
    r_net = float(net_r(sig.side, plan.entry, exit_p, plan.risk, RISK_INR, cfg))
    return {"symbol": symbol, "side": sig.side.upper(), "entry_date": day.date.isoformat(),
            "exit_date": day.date.isoformat(), "entry": round(plan.entry, 2), "stop": plan.stop,
            "target": plan.target, "exit": round(float(exit_p), 2), "reason": reason,
            "r_gross": round(r_gross, 3), "r_net": round(r_net, 3),
            "gross_pct": round(r_gross * plan.risk_pct, 3), "net_pct": round(r_net * plan.risk_pct, 3),
            "risk_pct": plan.risk_pct, "note": sig.note}


def random_twin(day: Day, sig: Signal, rng: np.random.Generator) -> Signal | None:
    """Same day, side and stop distance, but a random entry bar after the opening range."""
    n = OR_MINUTES // BAR
    last = max(i for i in range(len(day)) if int(day.t[i]) + BAR <= NOT_AFTER)
    if last <= n:
        return None
    i = int(rng.integers(n, last + 1))
    entry = float(day.c[i])
    dist = abs(sig.entry - sig.stop) / sig.entry
    stop = entry * (1 - dist) if sig.side == "long" else entry * (1 + dist)
    r = sig.target_r if sig.target_r else (abs(sig.target_price - sig.entry) / abs(sig.entry - sig.stop))
    return Signal(sig.side, i, entry, round(stop, 2), target_r=round(float(r), 2))


SETUPS = {
    "ict_orb_fvg": ("15-minute ORB + fair value gap", lambda day, prev, v: orb_fvg_signal(day)),
    "ict_sweep_fvg": ("Liquidity sweep -> 30m FVG retrace (ERL -> IRL -> ERL)",
                      lambda day, prev, v: sweep_fvg_signal(day, prev, target=v or "2R") if prev else None),
}

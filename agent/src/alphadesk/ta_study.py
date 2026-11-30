"""Scores the TradingAgents experiment exactly as PREREGISTRATION.md (v1) says. Nothing here is tuned.

Outcomes come from the local NSE bhavcopy store (split/bonus adjusted) and NIFTY 500 from the same store:
forward excess return at 5, 10 (primary) and 20 sessions after each enrolled day's close. No exit rule.

The verdict is the pre-registered one: H1 (partial Spearman IC of the signed view against the 10-session
excess return, after the board score) against within-day shuffles of the verdicts, with the
Haybittle-Peto early stop and the futility stop. Everything else is reported but can't change it.
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from src.alphadesk import ta_agents

logger = logging.getLogger(__name__)

PREREG_PATH = Path(__file__).resolve().parents[3] / "deploy" / "alphadesk" / "tradingagents" / "PREREGISTRATION.md"
PREREG_SHA256 = "cbef2fa307d29020158953fd370585148d9f444c15856f1f65b16779beeda3d6"
HORIZONS = (5, 10, 20)
PRIMARY = 10
N_TARGET, N_EARLY, N_FUTILITY = 800, 200, 400
P_EARLY, P_FINAL, FUTILITY_IC = 0.001, 0.05, 0.02
KAPPA_MIN, KAPPA_PAIRS = 0.4, 20
LEAK_WARN = 0.05
OVERLAP_HIGH = 0.6
N_PERM, N_BOOT = 10_000, 5_000
_CACHE: dict[str, Any] = {}


# --- outcomes ------------------------------------------------------------------------------------------


def store_prices() -> Callable[[str, str], dict[int, float | None]]:
    """symbol, day -> {h: excess return} from the NSE store (None where h sessions haven't passed yet)."""
    import pandas as pd

    from backtest.loaders import nse_store
    from backtest.loaders.nse_corporate_actions import apply_factors

    root = nse_store.store_dir()
    index = nse_store.read_index(root)
    cache: dict[str, Any] = {}

    def closes(sym: str):
        if sym not in cache:
            hist = nse_store.symbol_history(root, sym)
            if hist is None:
                cache[sym] = None
            else:
                factors, divs = nse_store.load_factors(root, sym)
                cache[sym] = apply_factors(hist[nse_store.BAR_COLUMNS], factors, divs, "price")["close"]
        return cache[sym]

    def fwd(sym: str, day: str) -> dict[int, float | None]:
        c = closes(sym)
        out: dict[int, float | None] = {h: None for h in HORIZONS}
        if c is None or index is None:
            return out
        ts = pd.Timestamp(day)
        if ts not in c.index or ts not in index.index:
            return out
        i, j = c.index.get_loc(ts), index.index.get_loc(ts)
        for h in HORIZONS:
            if i + h < len(c) and j + h < len(index):
                stock = float(c.iloc[i + h]) / float(c.iloc[i]) - 1
                mkt = float(index["close"].iloc[j + h]) / float(index["close"].iloc[j]) - 1
                out[h] = stock - mkt
        return out

    return fwd


# --- the data ------------------------------------------------------------------------------------------


def signed(a: dict[str, Any]) -> float:
    conf = a.get("confidence")
    return float(a["vote"]) * ((conf / 100.0) if conf is not None else 0.5)


def collect(prices: Callable[[str, str], dict[int, float | None]] | None = None) -> list[dict[str, Any]]:
    """One row per enrolled stock per day, both arms, with its answer (if researched) and outcomes."""
    prices = prices or store_prices()
    out = []
    for day in ta_agents.days():
        data = ta_agents._load(day)
        if data.get("prereg") != ta_agents.PREREG:
            continue
        answers, retest = data.get("answers") or {}, data.get("retest") or {}
        for p in data.get("pool") or []:
            a = answers.get(p["symbol"]) or {}
            row = {"day": day, "symbol": p["symbol"], "arm": p["arm"], "score": p.get("score"),
                   "kronos": p.get("kronos_change_pct"), "asked": bool(a), "error": a.get("error"),
                   "verdict": a.get("verdict"), "vote": a.get("vote"), "confidence": a.get("confidence"),
                   "leak": bool(a.get("leak_suspect")), "tokens": a.get("tokens"), "seconds": a.get("seconds"),
                   "retest_verdict": (retest.get(p["symbol"]) or {}).get("verdict")}
            try:
                fwd = prices(p["symbol"], day)
            except Exception:  # noqa: BLE001
                fwd = {}
            for h in HORIZONS:
                row[f"x{h}"] = fwd.get(h)
            out.append(row)
    return out


# --- statistics ----------------------------------------------------------------------------------------


def _rank(a: np.ndarray) -> np.ndarray:
    order = a.argsort(kind="mergesort")
    r = np.empty(len(a))
    r[order] = np.arange(len(a))
    # average ties
    _, inv, counts = np.unique(a, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, weights=r)
    return sums[inv] / counts[inv]


def _resid(y: np.ndarray, z: np.ndarray) -> np.ndarray:
    X = np.column_stack([np.ones(len(z)), z])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return y - X @ beta


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d) if d > 0 else 0.0


def partial_ic(s: np.ndarray, y: np.ndarray, z: np.ndarray) -> float:
    rz = _rank(z)
    return _corr(_resid(_rank(s), rz), _resid(_rank(y), rz))


def spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    return _corr(_rank(a), _rank(b)) if len(a) > 2 else None


def perm_p(s: np.ndarray, y: np.ndarray, z: np.ndarray, days: np.ndarray, n: int = N_PERM, seed: int = 1) -> float:
    """One-sided p against verdicts shuffled within each day (each day's mix of views kept)."""
    rng = np.random.default_rng(seed)
    rz = _rank(z)
    ry = _resid(_rank(y), rz)
    obs = _corr(_resid(_rank(s), rz), ry)
    groups = [np.flatnonzero(days == d) for d in np.unique(days)]
    hits = 0
    sp = s.copy()
    for _ in range(n):
        for g in groups:
            sp[g] = s[rng.permutation(g)]
        if _corr(_resid(_rank(sp), rz), ry) >= obs - 1e-12:
            hits += 1
    return (hits + 1) / (n + 1)


def boot_days(stat: Callable[[np.ndarray], float | None], days: np.ndarray, n: int = N_BOOT, seed: int = 2,
              levels: tuple[float, ...] = (0.90, 0.95)) -> dict[str, list[float] | None]:
    """Ranges from resampling whole days. ``stat`` gets the row indices of the resample."""
    rng = np.random.default_rng(seed)
    uniq = np.unique(days)
    idx = {d: np.flatnonzero(days == d) for d in uniq}
    vals = []
    for _ in range(n):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        v = stat(np.concatenate([idx[d] for d in pick]))
        if v is not None and np.isfinite(v):
            vals.append(v)
    if len(vals) < 50:
        return {f"ci{int(lv * 100)}": None for lv in levels}
    a = np.array(vals)
    return {f"ci{int(lv * 100)}": [float(np.quantile(a, (1 - lv) / 2)), float(np.quantile(a, 1 - (1 - lv) / 2))]
            for lv in levels}


def kappa(a: list[str], b: list[str]) -> float | None:
    if not a:
        return None
    cats = ["BUY", "HOLD", "SELL"]
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in cats)
    return 1.0 if pe >= 1 else (po - pe) / (1 - pe)


def verdict(n: int, p: float | None, ci90: list[float] | None) -> dict[str, str]:
    if n >= N_TARGET and p is not None:
        return {"state": "edge" if p < P_FINAL else "no_edge", "text": (
            f"Edge: p = {p:.3f} at n = {n} (the bar was 0.05)." if p < P_FINAL else
            f"No edge found: p = {p:.3f} at n = {n}.")}
    if n >= N_EARLY and p is not None and p < P_EARLY:
        return {"state": "edge", "text": f"Edge (early stop): p = {p:.4f} at n = {n}, under the 0.001 bar."}
    if n >= N_FUTILITY and ci90 is not None and ci90[1] < FUTILITY_IC:
        return {"state": "no_edge", "text": f"No edge found (futility): the 90% range for the IC tops out at {ci90[1]:.3f}."}
    return {"state": "collecting", "text": f"Collecting: {n} of {N_TARGET} usable answers. Too early to say anything."}


def prereg_check() -> dict[str, Any]:
    try:
        sha = hashlib.sha256(PREREG_PATH.read_bytes()).hexdigest()
    except OSError:
        return {"file": "missing", "sha256": None, "matches": None}
    return {"file": "present", "sha256": sha, "matches": sha == PREREG_SHA256}


def report(rows: list[dict[str, Any]] | None = None, *, n_perm: int = N_PERM, n_boot: int = N_BOOT) -> dict[str, Any]:
    rows = collect() if rows is None else rows
    researched = [r for r in rows if r["arm"] == "researched"]
    answered = [r for r in researched if r.get("vote") is not None]
    leaks = [r for r in answered if r["leak"]]
    usable_all = [r for r in answered if not r["leak"] and r.get("score") is not None]
    out: dict[str, Any] = {
        "prereg": {"version": ta_agents.PREREG, **prereg_check()},
        "days": len({r["day"] for r in rows}),
        "enrolled": {"researched": len(researched), "control": sum(r["arm"] == "control" for r in rows)},
        "answered": len(answered),
        "missing": len(researched) - len(answered),
        "leak_suspect": len(leaks),
        "leak_warning": bool(answered) and len(leaks) / len(answered) > LEAK_WARN,
        "views": {v: sum(r["verdict"] == v for r in answered) for v in ("BUY", "HOLD", "SELL")},
    }

    def h1(h: int, perm: bool) -> dict[str, Any]:
        u = [r for r in usable_all if r.get(f"x{h}") is not None]
        res: dict[str, Any] = {"horizon": h, "n": len(u), "ic": None, "p": None, "ci90": None, "ci95": None}
        if len(u) < 10 or len({r["day"] for r in u}) < 3:
            return res
        s = np.array([signed(r) for r in u])
        y = np.array([r[f"x{h}"] for r in u], dtype=float)
        z = np.array([r["score"] for r in u], dtype=float)
        d = np.array([r["day"] for r in u])
        res["ic"] = partial_ic(s, y, z)
        if perm:
            res["p"] = perm_p(s, y, z, d, n=n_perm)
        res.update(boot_days(lambda ix: partial_ic(s[ix], y[ix], z[ix]) if len(set(s[ix])) > 1 else None, d, n=n_boot))
        return res

    primary = h1(PRIMARY, True)
    out["h1"] = primary
    out["h1_secondary"] = [h1(h, True) for h in HORIZONS if h != PRIMARY]
    out["verdict"] = verdict(primary["n"], primary["p"], primary["ci90"])

    # H2: researched BUYs (and HOLD + SELL) minus the control arm, 10 sessions.
    ctrl = [r for r in rows if r["arm"] == "control" and r.get(f"x{PRIMARY}") is not None]
    h2 = {}
    for key, views in (("buy_minus_control", {"BUY"}), ("hold_sell_minus_control", {"HOLD", "SELL"})):
        grp = [r for r in usable_all if r["verdict"] in views and r.get(f"x{PRIMARY}") is not None]
        item: dict[str, Any] = {"n": len(grp), "n_control": len(ctrl), "diff": None, "ci95": None}
        if grp and ctrl:
            both = grp + ctrl
            x = np.array([r[f"x{PRIMARY}"] for r in both], dtype=float)
            is_g = np.array([True] * len(grp) + [False] * len(ctrl))
            d = np.array([r["day"] for r in both])

            def diff(ix: np.ndarray) -> float | None:
                g, c = x[ix][is_g[ix]], x[ix][~is_g[ix]]
                return float(g.mean() - c.mean()) if len(g) and len(c) else None

            item["diff"] = diff(np.arange(len(both)))
            item["ci95"] = boot_days(diff, d, n=n_boot, levels=(0.95,))["ci95"]
        h2[key] = item
    out["h2"] = h2

    # Calibration of BUY confidence.
    cal = [r for r in usable_all if r["verdict"] == "BUY" and r.get("confidence") is not None and r.get(f"x{PRIMARY}") is not None]
    bands = []
    for lo, hi in ((0, 50), (50, 70), (70, 85), (85, 101)):
        b = [r for r in cal if lo <= r["confidence"] < hi]
        if b:
            bands.append({"band": f"{lo}-{min(hi, 100)}", "n": len(b), "said": float(np.mean([r["confidence"] for r in b])) / 100,
                          "hit": float(np.mean([r[f"x{PRIMARY}"] > 0 for r in b]))})
    out["calibration"] = {"n": len(cal), "brier": float(np.mean([(r["confidence"] / 100 - (r[f"x{PRIMARY}"] > 0)) ** 2 for r in cal])) if cal else None,
                          "bands": bands}

    # The repeat check.
    pairs = [(r["verdict"], r["retest_verdict"]) for r in answered if r.get("retest_verdict")]
    k = kappa([a for a, _ in pairs], [b for _, b in pairs])
    out["repeat"] = {"pairs": len(pairs), "kappa": k,
                     "unreliable": len(pairs) >= KAPPA_PAIRS and k is not None and k < KAPPA_MIN}

    # Overlap with what the board already knows.
    sc = [r for r in usable_all]
    ov_score = spearman(np.array([signed(r) for r in sc]), np.array([r["score"] for r in sc], dtype=float)) if len(sc) > 2 else None
    kr = [r for r in sc if r.get("kronos") is not None]
    ov_kr = spearman(np.array([signed(r) for r in kr]), np.array([r["kronos"] for r in kr], dtype=float)) if len(kr) > 2 else None
    out["overlap"] = {"with_board_score": ov_score, "with_kronos": ov_kr,
                      "mostly_repeats": any(v is not None and abs(v) > OVERLAP_HIGH for v in (ov_score, ov_kr))}

    toks = [r["tokens"] for r in answered if r.get("tokens")]
    secs = [r["seconds"] for r in answered if r.get("seconds")]
    out["cost"] = {"median_tokens": float(np.median(toks)) if toks else None,
                   "median_minutes": float(np.median(secs)) / 60 if secs else None}
    return out


def cached_report(max_age_s: int = 3600) -> dict[str, Any]:
    hit = _CACHE.get("r")
    if hit and time.time() - hit[0] < max_age_s:
        return hit[1]
    r = report()
    _CACHE["r"] = (time.time(), r)
    return r

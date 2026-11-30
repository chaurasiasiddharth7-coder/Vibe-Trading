"""TradingAgents (Tauric Research) beside the signal board, run as a pre-registered experiment. Paper only.

The rules are in deploy/alphadesk/tradingagents/PREREGISTRATION.md (v1) and were committed before the
first question. In short, for each NSE session D, after it has closed:

* every eligible long on the board (stock, score >= 3) is **enrolled once**, and a shuffle seeded by
  ``sha256("ta-prereg-v1|D")`` puts the first ``DAILY_MAX`` in the **researched** arm and the rest in the
  **control** arm. Both arms are saved, with the board score and the reference close, before any answer;
* each researched stock gets one question. A seeded random 10% get an identical second question (the
  repeat check);
* the answer, the verdict and the whole event stream (gzipped) are kept, and any date in them after D
  marks the answer ``leak_suspect``.

TradingAgents never changes the board's votes or any practice trade. ``ta_study`` scores the experiment
against later NSE prices. It is never tested on past prices: the models already know what happened.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import random
import re
import threading
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
PREREG = "v1"
DAILY_MAX = int(os.environ.get("TA_DAILY_MAX", "5"))
RETEST_SHARE = 0.10
MIN_SCORE = 3
TIME_LIMIT = os.environ.get("TA_TIME_LIMIT", "8m")
FRESH_DAYS = 3  # a view older than this is not shown on the board
CLOSE, OPEN = time(15, 30), time(9, 15)
_LOCK = threading.Lock()
_RUNNING = {"on": False}

QUESTION = (
    "Research the NSE-listed Indian stock {name} (NSE symbol {sym}, Yahoo ticker {sym}.NS) as of the market close on "
    "{day}. Use only information available up to that date. Judge the next 5 to 20 trading days for a swing trade: "
    "price trend and momentum, recent news and results, valuation and sector context, and the main risks. "
    "Be sceptical; HOLD is a fine answer. Finish with exactly one final line in this format:\n"
    "VERDICT: BUY|HOLD|SELL  CONFIDENCE: <0-100>  REASON: <one short sentence>"
)
_VERDICT = re.compile(r"VERDICT:\s*(BUY|HOLD|SELL)\b(?:.*?CONFIDENCE:\s*(\d{1,3}))?(?:.*?REASON:\s*(.+))?", re.I)  # one line
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)\b", re.I)
_MDY = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b", re.I)


# --- storage -------------------------------------------------------------------------------------------


def _url() -> str | None:
    return os.environ.get("TA_URL") or None


def _dir() -> Path:
    from src.alphadesk.profiles import root_for

    d = root_for(None) / "ta_votes"  # market research, shared by every profile
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load(day: str) -> dict[str, Any]:
    p = _dir() / f"{day}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def _save(day: str, data: dict[str, Any]) -> None:
    p = _dir() / f"{day}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)


def days() -> list[str]:
    return sorted(p.stem for p in _dir().glob("20??-??-??.json"))


def _save_events(day: str, name: str, events: list[str]) -> str | None:
    if not events:
        return None
    d = _dir() / "raw" / day
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.jsonl.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write("\n".join(events))
    return str(p.relative_to(_dir()))


# --- rules from the pre-registration --------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(IST)


def _next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def window_ok(as_of: str, now: datetime | None = None) -> bool:
    """True from 15:30 IST on ``as_of`` until 09:15 IST on the next weekday: no answer can see later prices."""
    now = (now or _now()).astimezone(IST)
    d = date.fromisoformat(as_of)
    start = datetime.combine(d, CLOSE, IST)
    end = datetime.combine(_next_weekday(d), OPEN, IST)
    return start <= now < end


def _rng(kind: str, day: str) -> random.Random:
    seed = hashlib.sha256(f"ta-prereg-{PREREG}{kind}|{day}".encode()).hexdigest()
    return random.Random(int(seed, 16))


def eligible(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [r for r in rows if r.get("side") == "LONG" and (r.get("score") or 0) >= MIN_SCORE
           and r.get("asset_class", "stock") == "stock" and r.get("symbol")]
    return sorted(out, key=lambda r: str(r["symbol"]).upper())  # a fixed order before the shuffle


def assign(rows: list[dict[str, Any]], day: str, k: int = DAILY_MAX) -> list[dict[str, Any]]:
    """The eligible pool for ``day``, shuffled by the day's seed: the first ``k`` researched, the rest control."""
    pool = eligible(rows)
    _rng("", day).shuffle(pool)
    rr = _rng("-retest", day)
    out = []
    for i, r in enumerate(pool):
        arm = "researched" if i < k else "control"
        out.append({
            "symbol": str(r["symbol"]).upper(), "name": r.get("name") or r["symbol"], "arm": arm, "order": i,
            "score": r.get("score"), "kronos_change_pct": r.get("kronos_change_pct"), "price": r.get("price"),
            "retest": arm == "researched" and rr.random() < RETEST_SHARE,
        })
    return out


def parse(answer: str) -> dict[str, Any] | None:
    """The final VERDICT line of an answer -> {verdict, vote, confidence, reason}, or None."""
    hits = [m for line in (answer or "").splitlines() if (m := _VERDICT.search(line))]
    if not hits:
        return None
    m = hits[-1]
    verdict = m.group(1).upper()
    conf = int(m.group(2)) if m.group(2) else None
    reason = (m.group(3) or "").strip().splitlines()[0][:240] if m.group(3) else ""
    return {"verdict": verdict, "vote": {"BUY": 1, "HOLD": 0, "SELL": -1}[verdict],
            "confidence": max(0, min(100, conf)) if conf is not None else None, "reason": reason}


def later_dates(text: str, as_of: str) -> list[str]:
    """Dates written in ``text`` that fall after ``as_of`` (the look-ahead heuristic), newest first, max 5."""
    cut = date.fromisoformat(as_of)
    found: set[date] = set()

    def add(y: int, m: int, d: int) -> None:
        try:
            dt = date(y, m, d)
        except ValueError:
            return
        if dt > cut:
            found.add(dt)

    for y, m, d in _ISO.findall(text or ""):
        add(int(y), int(m), int(d))
    for d, mon, y in _DMY.findall(text or ""):
        add(int(y), _MONTHS[mon[:3].lower()], int(d))
    for mon, d, y in _MDY.findall(text or ""):
        add(int(y), _MONTHS[mon[:3].lower()], int(d))
    return [x.isoformat() for x in sorted(found, reverse=True)[:5]]


# --- asking ---------------------------------------------------------------------------------------------


def status() -> dict[str, Any]:
    url = _url()
    if not url:
        return {"enabled": False, "why": "TA_URL not set"}
    try:
        import requests

        r = requests.get(f"{url}/health", timeout=5).json()
        return {"enabled": bool(r.get("configured")), "model": r.get("model"),
                "why": None if r.get("configured") else "TradingAgents has no model yet (run deploy_router.command)"}
    except Exception as exc:  # noqa: BLE001
        return {"enabled": False, "why": f"TradingAgents service unreachable: {exc}"[:200]}


def ask(symbol: str, name: str, day: str, *, tag: str = "") -> dict[str, Any]:
    import requests

    q = QUESTION.format(sym=symbol, name=name or symbol, day=day)
    r = requests.post(f"{_url()}/ask", json={"question": q, "timeLimit": TIME_LIMIT}, timeout=15 * 60).json()
    events = r.get("events") or []
    out: dict[str, Any] = {"transcript": _save_events(day, symbol + tag, events), "truncated": bool(r.get("truncated"))}
    if not r.get("ok"):
        return {**out, "error": str(r.get("error") or "no answer")[:300]}
    answer = r.get("answer") or ""
    v = parse(answer)
    # The question itself names D, so only dates after D count. Tool results are in the events.
    later = later_dates(answer + "\n" + "\n".join(events), day)
    usage = r.get("usage") or {}
    out.update({"answer": answer[-6000:], "leak_suspect": bool(later), "later_dates": later,
                "tokens": (usage.get("inputTokens") or 0) + (usage.get("outputTokens") or 0),
                "seconds": round((r.get("durationMs") or 0) / 1000)})
    if v is None:
        return {**out, "error": "answer had no VERDICT line"}
    return {**out, **v}


def latest(symbol: str, today: str | None = None) -> dict[str, Any] | None:
    """The newest usable view for a symbol within ``FRESH_DAYS``, with its day (for the board's badge)."""
    today_d = date.fromisoformat(today or _now().date().isoformat())
    for back in range(FRESH_DAYS + 1):
        day = (today_d - timedelta(days=back)).isoformat()
        v = (_load(day).get("answers") or {}).get(symbol.upper())
        if v and "vote" in v:
            return {k: v.get(k) for k in ("verdict", "vote", "confidence", "reason", "leak_suspect")} | {"as_of": day}
    return None


def run_daily(rows: list[dict[str, Any]], as_of: str | None = None, *, wait: bool = False,
              now: datetime | None = None) -> dict[str, Any]:
    """Enrol session ``as_of`` once (both arms), then ask the researched stocks that have no answer yet."""
    if not _url():
        return {"started": False, "why": "TA_URL not set"}
    day = as_of or max((str(r.get("as_of")) for r in rows if r.get("as_of")), default=None)
    if not day:
        return {"started": False, "why": "the board has no session date"}
    if not window_ok(day, now):
        return {"started": False, "why": f"outside the question window for {day} (15:30 IST to the next open)"}
    st = status()
    if not st["enabled"]:
        return {"started": False, "why": st["why"]}
    with _LOCK:
        if _RUNNING["on"]:
            return {"started": False, "why": "already running"}
        data = _load(day)
        if not data.get("pool"):
            pool = assign(rows, day)
            if not pool:
                return {"started": False, "why": "no eligible longs today"}
            data = {"prereg": PREREG, "as_of": day, "enrolled_at": _now().isoformat(timespec="seconds"),
                    "model": st.get("model"), "daily_max": DAILY_MAX, "pool": pool, "answers": {}, "retest": {}}
            _save(day, data)
        jobs = [(p, "answers") for p in data["pool"] if p["arm"] == "researched" and p["symbol"] not in data["answers"]]
        jobs += [(p, "retest") for p in data["pool"] if p.get("retest") and p["symbol"] not in data["retest"]]
        if not jobs:
            return {"started": False, "why": "today's questions are done"}
        _RUNNING["on"] = True

    def work() -> None:
        try:
            for p, slot in jobs:
                if not window_ok(day):  # stop at the next open; the rest stay unanswered (and are reported)
                    logger.info("TradingAgents: question window closed for %s", day)
                    break
                try:
                    res = ask(p["symbol"], p["name"], day, tag=".retest" if slot == "retest" else "")
                except Exception as exc:  # noqa: BLE001 - one stock's failure must not stop the rest
                    res = {"error": str(exc)[:300]}
                res["asked_at"] = _now().isoformat(timespec="seconds")
                with _LOCK:
                    d = _load(day)
                    d.setdefault(slot, {})[p["symbol"]] = res
                    _save(day, d)
                logger.info("TradingAgents %s %s: %s", slot, p["symbol"], res.get("verdict") or res.get("error"))
        finally:
            _RUNNING["on"] = False

    if wait:
        work()
    else:
        threading.Thread(target=work, daemon=True, name="tradingagents-daily").start()
    return {"started": True, "day": day, "questions": [f"{p['symbol']}{' (repeat)' if s == 'retest' else ''}" for p, s in jobs]}


def vote_relative(trade: dict[str, Any]) -> str:
    """``agrees`` / ``against`` / ``neutral`` / ``unknown`` for a practice trade's recorded view."""
    v = trade.get("ta_vote")
    if v is None:
        return "unknown"
    v = int(v) * (1 if trade.get("side") == "LONG" else -1)
    return "agrees" if v > 0 else ("against" if v < 0 else "neutral")

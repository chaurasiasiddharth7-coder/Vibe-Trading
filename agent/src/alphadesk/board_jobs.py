"""Background jobs for wide board scans and past tests.

A Nifty 500 scan takes minutes (Yahoo is rate-limited), too long for one
HTTP request. Jobs run in a thread; the UI polls progress. The last finished
board per universe is saved so the page opens instantly next time.

Jobs are also written to a small SQLite file (``~/.vibe-trading/board_jobs.db``), so a
restart does not lose them: finished jobs stay readable, and a job that was still
running is started again under the same id (once; a job that keeps killing the
server is marked failed instead). The page keeps polling the id it already has.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from src.alphadesk import profiles

logger = logging.getLogger(__name__)

_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
_MAX_JOBS = 20
_KEEP_DAYS = 7
_MAX_ATTEMPTS = 2  # first run + one resume after a restart
_WRITE_EVERY_S = 0.5  # progress is saved at most this often
_DB_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, profile TEXT,
  status TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  phase TEXT, params TEXT NOT NULL DEFAULT '{}', attempts INTEGER NOT NULL DEFAULT 1,
  started_at TEXT NOT NULL, finished_at TEXT, result TEXT, error TEXT
)"""


def _db_path() -> Path:
    return Path.home() / ".vibe-trading" / "board_jobs.db"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(_SCHEMA)
    return con


def _persist(job: dict[str, Any], params: dict[str, Any] | None = None, attempts: int | None = None) -> None:
    """Best effort: a full disk or a locked file must never break a running scan."""
    try:
        with _DB_LOCK, _connect() as con:
            if params is not None:
                con.execute(
                    "INSERT OR REPLACE INTO jobs (id, kind, key, profile, status, done, total, phase, params, attempts,"
                    " started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (job["id"], job["kind"], job["key"], job.get("profile"), job["status"], job["done"], job["total"],
                     job.get("phase"), json.dumps(params), attempts or 1, job["started_at"]),
                )
                return
            terminal = job["status"] != "running"
            con.execute(
                "UPDATE jobs SET status=?, done=?, total=?, phase=?, finished_at=?, result=?, error=? WHERE id=?",
                (job["status"], job["done"], job["total"], job.get("phase"),
                 datetime.now(timezone.utc).isoformat() if terminal else None,
                 json.dumps(job["result"], default=str) if terminal and job.get("result") is not None else None,
                 job.get("error"), job["id"]),
            )
    except Exception:  # noqa: BLE001
        logger.warning("board job %s could not be saved", job.get("id"), exc_info=True)


def _prune() -> None:
    try:
        cutoff = datetime.fromtimestamp(time.time() - _KEEP_DAYS * 86400, timezone.utc).isoformat()
        with _DB_LOCK, _connect() as con:
            con.execute("DELETE FROM jobs WHERE status != 'running' AND COALESCE(finished_at, started_at) < ?", (cutoff,))
    except Exception:  # noqa: BLE001
        logger.debug("board job prune skipped", exc_info=True)


def _from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "kind": row["kind"], "key": row["key"], "profile": row["profile"], "status": row["status"],
        "done": row["done"], "total": row["total"], "phase": row["phase"], "started_at": row["started_at"],
        "result": json.loads(row["result"]) if row["result"] else None, "error": row["error"],
    }


def _last_path(universe: str):
    from src.alphadesk.store import alphadesk_root

    d = alphadesk_root() / "board_last"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{universe}.json"


def save_last(universe: str, board: dict[str, Any]) -> None:
    _last_path(universe).write_text(json.dumps(board, default=str), encoding="utf-8")


def load_last(universe: str) -> dict[str, Any] | None:
    path = _last_path(universe)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _launch(job_id: str, kind: str, key: str, work: Callable[..., Any], profile: str | None) -> None:
    last_write = [0.0]

    def progress(done: int, total: int, **extra: Any) -> None:
        job = _JOBS[job_id]
        job.update(done=done, total=total, **extra)
        now = time.monotonic()
        if now - last_write[0] >= _WRITE_EVERY_S:
            last_write[0] = now
            _persist(job)

    def run() -> None:
        try:
            result = work(progress)
            _JOBS[job_id].update(status="done", result=result)
        except Exception as exc:
            logger.exception("board job %s failed", job_id)
            _JOBS[job_id].update(status="failed", error=str(exc))
        _persist(_JOBS[job_id])

    def in_profile() -> None:
        with profiles.use(profile):
            run()

    threading.Thread(target=in_profile, name=f"board-{kind}-{key}", daemon=True).start()


def _start(kind: str, key: str, params: dict[str, Any]) -> str:
    profile = profiles.current_id()
    with _LOCK:
        for job in _JOBS.values():
            if job["kind"] == kind and job["key"] == key and job["status"] == "running" and job.get("profile") == profile:
                return job["id"]
        if len(_JOBS) >= _MAX_JOBS:
            for old in [j for j in _JOBS.values() if j["status"] != "running"][: len(_JOBS) - _MAX_JOBS + 1]:
                _JOBS.pop(old["id"], None)
        job_id = str(uuid.uuid4())
        _JOBS[job_id] = {
            "id": job_id,
            "kind": kind,
            "key": key,
            "profile": profile,
            "status": "running",
            "done": 0,
            "total": 0,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "result": None,
            "error": None,
        }
        _persist(_JOBS[job_id], params=params)
    _launch(job_id, kind, key, _WORKERS[kind](**params), profile)
    return job_id


def recover() -> dict[str, int]:
    """Call once at server start: run again the jobs a restart cut short, fail the ones that already had their retry."""
    out = {"resumed": 0, "failed": 0}
    try:
        with _DB_LOCK, _connect() as con:
            rows = con.execute("SELECT * FROM jobs WHERE status='running'").fetchall()
    except Exception:  # noqa: BLE001
        logger.warning("board jobs: could not read the job file", exc_info=True)
        return out
    for row in rows:
        job_id = row["id"]
        with _LOCK:
            if job_id in _JOBS:
                continue  # already live in this process
        worker = _WORKERS.get(row["kind"])
        try:
            params = json.loads(row["params"] or "{}")
            if worker is None or row["attempts"] >= _MAX_ATTEMPTS:
                raise RuntimeError("the server restarted while this check was running")
            work = worker(**params)
        except Exception as exc:  # noqa: BLE001
            with _DB_LOCK, _connect() as con:
                con.execute("UPDATE jobs SET status='failed', error=?, finished_at=? WHERE id=?",
                            (str(exc), datetime.now(timezone.utc).isoformat(), job_id))
            out["failed"] += 1
            continue
        with _DB_LOCK, _connect() as con:
            con.execute("UPDATE jobs SET attempts=attempts+1, done=0, total=0, phase=NULL WHERE id=?", (job_id,))
        job = _from_row(row)
        job.update(done=0, total=0, phase=None)
        with _LOCK:
            _JOBS[job_id] = job
        _launch(job_id, row["kind"], row["key"], work, row["profile"])
        out["resumed"] += 1
    _prune()
    if out["resumed"] or out["failed"]:
        logger.info("board jobs after restart: %s", out)
    return out


def recover_safely() -> None:
    """``recover`` for server start-up: a bad job file must never stop the server."""
    try:
        recover()
    except Exception:  # noqa: BLE001
        logger.warning("board job recovery failed", exc_info=True)


def _forecast_available() -> bool:
    from src.alphadesk.signal_board import _kronos_available

    try:
        return _kronos_available()
    except Exception:  # noqa: BLE001
        return False


def _scan_work(universe: str, include_funds: bool) -> Callable[..., Any]:
    from src.alphadesk.board_paper import settle_open_trades
    from src.alphadesk.index_lists import scan_list
    from src.alphadesk.signal_board import build_board

    def work(progress):
        try:
            settled = settle_open_trades()
        except Exception:
            logger.exception("board paper settle failed")
            settled = []
        members = scan_list(universe, include_funds=include_funds)
        if not members:
            raise RuntimeError(f"no members for {universe} (NSE list unavailable)")
        # Pass 1: every stock from prices (seconds with the NSE store). The page shows these ideas at once.
        board = build_board(members=members, with_kronos=False, universe_key=universe,
                            progress=lambda d, t: progress(d, t, phase="prices"))
        board = {**board, "just_closed": settled, "include_funds": include_funds}
        if not _forecast_available():
            save_last(universe, board)
            _ask_tradingagents(board)
            return board
        save_last(universe, {**board, "forecast_pending": True})
        progress(0, len(members), phase="forecast")  # the page now loads the saved price-only board
        # Pass 2: the AI forecast for the stocks whose price votes already lean one way (prices are cached now).
        full = build_board(members=members, with_kronos=True, universe_key=universe,
                           progress=lambda d, t: progress(d, t, phase="forecast"))
        full = {**full, "just_closed": settled, "include_funds": include_funds}
        save_last(universe, full)
        _ask_tradingagents(full)
        return full

    return work


def _ask_tradingagents(board: dict) -> None:
    """The TradingAgents indicator: today's top longs, in the background (never blocks or changes the board)."""
    try:
        from src.alphadesk import ta_agents

        logger.info("TradingAgents: %s", ta_agents.run_daily(board.get("rows") or []))
    except Exception:  # noqa: BLE001
        logger.warning("TradingAgents indicator skipped", exc_info=True)


def _replay_work(universe: str) -> Callable[..., Any]:
    from src.alphadesk.board_replay import run_replay
    from src.alphadesk.index_lists import scan_list

    def work(progress):
        syms = [m["symbol"] for m in scan_list(universe, include_funds=True)]
        return run_replay(syms, universe_key=universe, progress=progress)

    return work


_WORKERS: dict[str, Callable[..., Callable[..., Any]]] = {"scan": _scan_work, "replay": _replay_work}


def start_scan(universe: str, *, include_funds: bool) -> str:
    return _start("scan", f"{universe}:{int(include_funds)}", {"universe": universe, "include_funds": include_funds})


def start_replay(universe: str) -> str:
    return _start("replay", universe, {"universe": universe})


def status(job_id: str) -> dict[str, Any] | None:
    job = _JOBS.get(job_id)
    if job is None:  # not live in this process: a finished job from before a restart
        try:
            with _DB_LOCK, _connect() as con:
                row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        except Exception:  # noqa: BLE001
            return None
        job = _from_row(row) if row else None
    if not job or job.get("profile") != profiles.current_id():
        return None  # another profile's job looks like no job
    return {k: v for k, v in job.items() if k != "profile"}

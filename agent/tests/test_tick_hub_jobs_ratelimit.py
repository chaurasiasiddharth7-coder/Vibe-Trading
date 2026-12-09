"""Persistent board jobs, the live-price hub and the request limiter."""

import asyncio
import time

import pytest

from src.alphadesk import board_jobs as BJ
from src.alphadesk import tick_hub as TH
from src.api import ratelimit as RL


def _wait(jid, n=200):
    for _ in range(n):
        if BJ.status(jid)["status"] != "running":
            break
        time.sleep(0.02)
    return BJ.status(jid)


@pytest.fixture
def jobs(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    BJ._JOBS.clear()
    monkeypatch.setattr(BJ, "save_last", lambda u, b: None)
    monkeypatch.setattr(BJ, "_forecast_available", lambda: False)
    monkeypatch.setattr("src.alphadesk.board_paper.settle_open_trades", lambda: [])
    monkeypatch.setattr("src.alphadesk.index_lists.scan_list", lambda u, include_funds: [{"symbol": "A"}])
    yield
    BJ._JOBS.clear()


def test_finished_job_survives_a_restart(jobs, monkeypatch):
    monkeypatch.setattr("src.alphadesk.signal_board.build_board", lambda **k: {"rows": [1]})
    jid = BJ.start_scan("core", include_funds=True)
    assert _wait(jid)["status"] == "done"
    BJ._JOBS.clear()  # a new process knows nothing in memory
    job = BJ.status(jid)
    assert job["status"] == "done" and job["result"]["rows"] == [1]


def test_running_job_is_resumed_once_under_the_same_id(jobs, monkeypatch):
    started = []
    monkeypatch.setattr("src.alphadesk.signal_board.build_board", lambda **k: started.append(1) or {"rows": []})
    # a row the old process left as running
    BJ._persist({"id": "j1", "kind": "scan", "key": "core:1", "profile": None, "status": "running", "done": 3,
                 "total": 9, "started_at": "2026-01-01T00:00:00+00:00"}, params={"universe": "core", "include_funds": True})
    assert BJ.recover() == {"resumed": 1, "failed": 0}
    assert _wait("j1")["status"] == "done" and started == [1]
    # it died again while running: the second restart gives up instead of looping
    for _ in range(100):  # the job's final save lands just after its memory state flips
        with BJ._connect() as con:
            if con.execute("SELECT status FROM jobs WHERE id='j1'").fetchone()[0] == "done":
                break
        time.sleep(0.02)
    with BJ._connect() as con:
        con.execute("UPDATE jobs SET status='running' WHERE id='j1'")
    BJ._JOBS.clear()
    assert BJ.recover() == {"resumed": 0, "failed": 1}
    assert BJ.status("j1")["status"] == "failed"


def test_other_profile_cannot_read_a_job(jobs, monkeypatch):
    monkeypatch.setattr("src.alphadesk.signal_board.build_board", lambda **k: {"rows": []})
    jid = BJ.start_scan("core", include_funds=True)
    _wait(jid)
    BJ._JOBS.clear()
    from src.alphadesk import profiles

    with profiles.use("ayushi"):
        assert BJ.status(jid) is None


def test_parse_symbols_cleans_and_caps():
    assert TH.parse_symbols("tcs, INFY.NS,tcs,,bad sym!,M&M") == ["TCS", "INFY", "M&M"]
    assert len(TH.parse_symbols(",".join(f"S{i}" for i in range(500)))) == TH.MAX_SYMBOLS


def test_hub_fetches_once_for_many_viewers_and_sends_only_changes():
    calls = []
    price = {"v": 100.0}

    def fetch(symbols):
        calls.append(list(symbols))
        return {s: {"ltp": price["v"], "prev_close": 99.0, "change_pct": 1.0} for s in symbols}

    async def go():
        hub = TH.TickHub(fetch, market_open=lambda: True)
        loop = asyncio.get_running_loop()
        a, b = hub.add(["TCS"], loop), hub.add(["TCS", "INFY"], loop)
        assert hub.watched() == ["INFY", "TCS"]
        hub.step(hub.watched())  # one upstream call for both viewers
        await asyncio.sleep(0.05)
        assert calls[-1] == ["INFY", "TCS"]
        assert a.queue.qsize() == 1 and b.queue.qsize() == 2
        hub.step(hub.watched())  # nothing moved: nothing sent
        await asyncio.sleep(0.05)
        assert a.queue.qsize() == 1
        price["v"] = 101.0
        hub.step(hub.watched())
        await asyncio.sleep(0.05)
        assert a.queue.qsize() == 2
        a.close()
        b.close()
        assert hub.watched() == []

    asyncio.run(go())


def test_slow_viewer_loses_oldest_ticks_not_the_hub():
    async def go():
        hub = TH.TickHub(lambda s: {}, market_open=lambda: True)
        v = hub.add(["TCS"], asyncio.get_running_loop())
        for i in range(TH.QUEUE_SIZE + 5):
            v._put({"symbol": "TCS", "ltp": i})
        assert v.queue.qsize() == TH.QUEUE_SIZE and v.dropped == 5
        v.close()

    asyncio.run(go())


def test_hub_survives_a_failing_source():
    def boom(symbols):
        raise RuntimeError("kite down")

    hub = TH.TickHub(boom, market_open=lambda: True)
    assert hub.step(["TCS"]) == 0 and hub.health()["error"] == "kite down"


def test_token_bucket_spends_then_refills():
    b = RL.TokenBuckets()
    assert [b.take("k", "all", 2, 3, now=0.0) for _ in range(3)] == [0, 0, 0]
    wait = b.take("k", "all", 2, 3, now=0.0)
    assert 0 < wait <= 0.5
    assert b.take("k", "all", 2, 3, now=1.0) == 0  # two tokens came back
    assert b.take("other", "all", 2, 3, now=0.0) == 0  # callers do not share


def test_middleware_returns_429_with_retry_after(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("API_RATE_LIMIT_RPS", "1")
    monkeypatch.setenv("API_RATE_LIMIT_BURST", "3")
    RL.reset()
    app = FastAPI()
    app.middleware("http")(RL.rate_limit_middleware)
    app.get("/x")(lambda: {"ok": True})
    app.get("/live")(lambda: {"ok": True})
    c = TestClient(app)
    codes = [c.get("/x").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429
    assert int(c.get("/x").headers["retry-after"]) >= 1
    assert all(c.get("/live").status_code == 200 for _ in range(10))  # the container health check is never limited
    monkeypatch.setenv("API_RATE_LIMIT_RPS", "0")
    assert c.get("/x").status_code == 200
    RL.reset()

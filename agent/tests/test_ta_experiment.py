"""The TradingAgents experiment: assignment, the question window, look-ahead flags, and the scoring rules."""

from __future__ import annotations

import hashlib
import random
from datetime import datetime

import numpy as np
import pytest

from src.alphadesk import ta_agents as T
from src.alphadesk import ta_study as S


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("src.alphadesk.profiles.root_for", lambda pid: tmp_path)
    monkeypatch.setenv("TA_URL", "http://ta.test")
    return tmp_path


def _rows(n=12):
    rows = [{"symbol": f"S{i:02d}", "side": "LONG", "score": 3 + i % 4, "asset_class": "stock", "as_of": "2026-12-01",
             "price": 100 + i, "kronos_change_pct": i / 10} for i in range(n)]
    rows += [{"symbol": "SHORTY", "side": "SHORT", "score": 5}, {"symbol": "LOW", "side": "LONG", "score": 2},
             {"symbol": "FUND", "side": "LONG", "score": 6, "asset_class": "etf"}]
    return rows


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=T.IST)


def test_parse_takes_the_last_verdict_line():
    v = T.parse("VERDICT: SELL earlier draft\n...\nVERDICT: BUY  CONFIDENCE: 140  REASON: strong results\nextra")
    assert v == {"verdict": "BUY", "vote": 1, "confidence": 100, "reason": "strong results"}
    assert T.parse("no verdict here") is None


def test_later_dates_flags_only_dates_after_the_session():
    text = "Results on 2026-11-28. Next board meet 5 Dec 2026; AGM December 3, 2026. As of 2026-12-01."
    assert T.later_dates(text, "2026-12-01") == ["2026-12-05", "2026-12-03"]
    assert T.later_dates("bad 2026-02-30 date", "2026-01-01") == []


def test_question_window_is_close_to_next_open():
    assert not T.window_ok("2026-12-04", at("2026-12-04T15:29"))
    assert T.window_ok("2026-12-04", at("2026-12-04T19:45"))
    assert T.window_ok("2026-12-04", at("2026-12-07T09:14"))  # Friday's window runs to Monday's open
    assert not T.window_ok("2026-12-04", at("2026-12-07T09:15"))


def test_assignment_is_reproducible_and_only_takes_eligible_longs():
    a = T.assign(_rows(), "2026-12-01", k=5)
    b = T.assign(list(reversed(_rows())), "2026-12-01", k=5)
    assert a == b  # the input order doesn't matter, only the day's seed
    assert {p["symbol"] for p in a} == {f"S{i:02d}" for i in range(12)}
    assert sum(p["arm"] == "researched" for p in a) == 5
    assert all(not p["retest"] for p in a if p["arm"] == "control")
    other = T.assign(_rows(), "2026-12-02", k=5)
    assert [p["symbol"] for p in other] != [p["symbol"] for p in a]
    # anyone can redo the shuffle from the published seed
    pool = sorted(f"S{i:02d}" for i in range(12))
    random.Random(int(hashlib.sha256(b"ta-prereg-v1|2026-12-01").hexdigest(), 16)).shuffle(pool)
    assert [p["symbol"] for p in a] == pool


def test_retest_share_is_about_ten_percent():
    hits = total = 0
    for d in range(1, 300):
        day = f"2027-{1 + d % 12:02d}-{1 + d % 28:02d}"
        for p in T.assign(_rows(), day, k=5):
            if p["arm"] == "researched":
                total += 1
                hits += p["retest"]
    assert 0.06 < hits / total < 0.14


def test_run_daily_enrols_both_arms_once_and_respects_the_window(store, monkeypatch):
    monkeypatch.setattr(T, "status", lambda: {"enabled": True, "model": "m"})
    asked = []

    def fake_ask(sym, name, day, tag=""):
        asked.append(sym + tag)
        return {"verdict": "BUY", "vote": 1, "confidence": 70, "reason": "x", "leak_suspect": False}

    monkeypatch.setattr(T, "ask", fake_ask)
    monkeypatch.setattr(T, "window_ok", lambda day, now=None: True)
    out = T.run_daily(_rows(), wait=True)
    assert out["started"] and out["day"] == "2026-12-01"
    data = T._load("2026-12-01")
    assert len(data["pool"]) == 12 and data["prereg"] == "v1"
    researched = [p["symbol"] for p in data["pool"] if p["arm"] == "researched"]
    assert sorted(data["answers"]) == sorted(researched)
    assert len(asked) == 5 + sum(p["retest"] for p in data["pool"])
    # a later scan the same day changes nothing
    assert T.run_daily(_rows(20), wait=True)["started"] is False
    assert len(T._load("2026-12-01")["pool"]) == 12
    assert T.latest("S00", today="2026-12-02") is None or T.latest(researched[0], today="2026-12-02")["verdict"] == "BUY"
    assert T.latest(researched[0], today="2026-12-02")["as_of"] == "2026-12-01"

    monkeypatch.setattr(T, "window_ok", lambda day, now=None: False)
    assert "window" in T.run_daily([{**r, "as_of": "2026-12-02"} for r in _rows()])["why"]


# --- scoring ----------------------------------------------------------------------------------------------


def _synthetic(n_days=60, k=5, n_ctrl=5, edge=0.0, seed=0, leak_every=0):
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_days):
        day = f"D{d:03d}"
        for i in range(k + n_ctrl):
            score = int(rng.integers(3, 8))
            arm = "researched" if i < k else "control"
            vote = int(rng.choice([-1, 0, 1])) if arm == "researched" else None
            conf = int(rng.integers(40, 95)) if arm == "researched" else None
            x = {h: float(rng.normal(0, 0.05) + edge * (vote or 0) + 0.002 * score) for h in S.HORIZONS}
            rows.append({"day": day, "symbol": f"{day}{i}", "arm": arm, "score": score, "kronos": float(rng.normal()),
                         "asked": arm == "researched", "error": None,
                         "verdict": {1: "BUY", 0: "HOLD", -1: "SELL"}.get(vote) if vote is not None else None,
                         "vote": vote, "confidence": conf,
                         "leak": bool(leak_every and arm == "researched" and len(rows) % leak_every == 0),
                         "tokens": 1000, "seconds": 300,
                         "retest_verdict": ("BUY" if vote == 1 else "HOLD") if arm == "researched" and i == 0 else None,
                         **{f"x{h}": x[h] for h in S.HORIZONS}})
    return rows


def test_report_finds_a_real_edge_and_not_a_fake_one():
    real = S.report(_synthetic(edge=0.03), n_perm=500, n_boot=300)
    assert real["h1"]["n"] == 300 and real["h1"]["ic"] > 0.2 and real["h1"]["p"] < 0.01
    assert real["h2"]["buy_minus_control"]["diff"] > real["h2"]["hold_sell_minus_control"]["diff"]
    null = S.report(_synthetic(edge=0.0, seed=3), n_perm=500, n_boot=300)
    assert null["h1"]["p"] > 0.01
    assert null["verdict"]["state"] == "collecting"  # 300 < 800 and nothing under 0.001


def test_leak_suspects_are_left_out_and_warned():
    r = S.report(_synthetic(edge=0.0, leak_every=7), n_perm=50, n_boot=50)
    assert r["leak_suspect"] > 0 and r["leak_warning"]
    assert r["h1"]["n"] == r["answered"] - r["leak_suspect"]


def test_verdict_rules_follow_the_preregistration():
    assert S.verdict(150, 0.0001, None)["state"] == "collecting"  # early stop needs n >= 200
    assert S.verdict(250, 0.0005, None)["state"] == "edge"
    assert S.verdict(250, 0.004, None)["state"] == "collecting"
    assert S.verdict(450, 0.3, [-0.05, 0.015])["state"] == "no_edge"  # futility
    assert S.verdict(450, 0.3, [-0.05, 0.03])["state"] == "collecting"
    assert S.verdict(800, 0.049, [0.0, 0.1])["state"] == "edge"
    assert S.verdict(800, 0.051, [0.0, 0.1])["state"] == "no_edge"


def test_kappa():
    assert S.kappa(["BUY", "HOLD", "SELL"], ["BUY", "HOLD", "SELL"]) == 1.0
    assert S.kappa([], []) is None
    assert abs(S.kappa(["BUY", "BUY", "HOLD", "HOLD"], ["BUY", "HOLD", "BUY", "HOLD"])) < 1e-9


def test_partial_ic_removes_what_the_board_score_already_says():
    rng = np.random.default_rng(5)
    z = rng.normal(size=500)
    s = z + rng.normal(scale=0.1, size=500)  # the view just repeats the score
    y = z + rng.normal(size=500)
    assert S.spearman(s, y) > 0.4
    assert abs(S.partial_ic(s, y, z)) < 0.1


def test_preregistration_file_matches_the_stored_hash():
    chk = S.prereg_check()
    assert chk["file"] == "present" and chk["matches"], "PREREGISTRATION.md changed: make it v2, don't edit v1"

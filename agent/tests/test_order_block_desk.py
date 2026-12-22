"""Order block suggestion page: X-Ray row, rankings, plan, OI reading, F&O list, ban list, board and charts."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.alphadesk import order_block_desk as D
from src.alphadesk import order_blocks as OB


def bars(rows, start="2024-01-01", volume=1e5):
    idx = pd.bdate_range(start, periods=len(rows))
    o, h, lo, c = (np.array([r[k] for r in rows], dtype=float) for k in range(4))
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": volume}, index=idx)


def uptrend_with_block(n_pre=230):
    """A slow uptrend, a swing high, a down candle, a strong break above the swing high, one more bar."""
    rows = []
    p = 100.0
    for _ in range(n_pre):
        p *= 1.002
        rows.append((p, p * 1.004, p * 0.996, p * 1.001))
    top = rows[-1][1]
    rows.append((p, top * 1.02, p * 0.998, p * 1.01))  # swing high
    hi = rows[-1][1]
    rows.append((p * 1.005, p * 1.008, p * 0.99, p * 0.995))
    rows.append((p * 0.995, p * 0.997, p * 0.98, p * 0.985))
    ob = (p * 0.985, p * 0.988, p * 0.97, p * 0.975)  # last down candle
    rows.append(ob)
    rows.append((p * 0.976, hi * 1.03, p * 0.975, hi * 1.025))  # break
    rows.append((hi * 1.025, hi * 1.05, hi * 1.02, hi * 1.04))
    return rows, ob


def test_movers_score_matches_the_published_rule():
    # clean rise: up side 2 > 2 x down side 0.5, move 1.5 on a 3% average range -> 0.5
    assert OB.strength(100, 102, 99.5, 101.5, 3.0) == pytest.approx(0.5)
    # choppy: both sides similar -> zero
    assert OB.strength(100, 102, 98.5, 101.5, 3.0) == 0.0
    # clean fall is negative
    assert OB.strength(100, 100.4, 97, 97.5, 2.5) == pytest.approx(-1.0)


def test_indicators():
    c = np.linspace(100, 120, 40)
    assert D.rsi(c) == 100.0
    assert D.efficiency_ratio(c) == pytest.approx(1.0)
    zig = np.array([100, 101] * 20, dtype=float)
    assert D.efficiency_ratio(zig) == pytest.approx(0.0)  # back where it started after 10 steps
    r = D.rsi(zig)
    assert 40 < r < 60


def test_oi_reading():
    assert D.oi_label(1.2, 3.0) == "long_buildup"
    assert D.oi_label(-1.2, 3.0) == "short_buildup"
    assert D.oi_label(1.2, -3.0) == "short_covering"
    assert D.oi_label(-1.2, -3.0) == "long_unwinding"
    assert D.oi_label(None, 3.0) is None
    assert D.oi_agrees("LONG", "short_covering") is True
    assert D.oi_agrees("SHORT", "long_buildup") is False
    assert D.oi_agrees("LONG", None) is None


INSTR = {
    "RELIANCE26DECFUT": {"instrument_type": "FUT", "name": "RELIANCE", "expiry": "2026-12-29"},
    "RELIANCE27JANFUT": {"instrument_type": "FUT", "name": "RELIANCE", "expiry": "2027-01-27"},
    "TCS26NOVFUT": {"instrument_type": "FUT", "name": "TCS", "expiry": "2026-11-25"},  # expired
    "TCS27JANFUT": {"instrument_type": "FUT", "name": "TCS", "expiry": "2027-01-27"},
    "NIFTY26DECFUT": {"instrument_type": "FUT", "name": "NIFTY", "expiry": "2026-12-29"},  # index: left out
    "RELIANCE26DEC1500CE": {"instrument_type": "CE", "name": "RELIANCE", "expiry": "2026-12-29"},
}


def test_near_futures_skip_indices_and_expired():
    got = D.near_futures(INSTR, today=pd.Timestamp("2026-12-17").date())
    assert got == {"RELIANCE": "RELIANCE26DECFUT", "TCS": "TCS27JANFUT"}


def test_futures_oi_change_against_the_last_session(tmp_path):
    store = tmp_path / "oi.json"
    store.write_text(json.dumps({"2026-12-16": {"RELIANCE": 1000}}))

    def quote(keys):
        return {"NFO:RELIANCE26DECFUT": {"oi": 1100, "last_price": 101.0, "ohlc": {"close": 100.0}},
                "NFO:TCS27JANFUT": {"oi": 500, "last_price": 99.0, "ohlc": {"close": 100.0}}}

    out = D.futures_oi(["RELIANCE", "TCS", "INFY"], quote_fn=quote, instruments=INSTR, store=store,
                       today=pd.Timestamp("2026-12-17").date())
    assert out["RELIANCE"]["oi_change_pct"] == pytest.approx(10.0)
    assert out["RELIANCE"]["label"] == "long_buildup"
    assert out["TCS"]["oi_change_pct"] is None and out["TCS"]["label"] is None  # first reading: no change yet
    assert "INFY" not in out
    kept = json.loads(store.read_text())
    assert kept["2026-12-17"] == {"RELIANCE": 1100, "TCS": 500}


def test_ban_list_parsing():
    text = "Securities in Ban For Trade Date 17-DEC-2026:\n1,SAIL\n2,RBLBANK\n"
    assert D.ban_list(fetch=lambda: text) == ["SAIL", "RBLBANK"]
    assert D.ban_list(fetch=lambda: (_ for _ in ()).throw(OSError("blocked"))) is None


def _retrace_quote(rows, ob):
    """A clean fall today from above the block into the block's top: the score is negative and the LONG block is
    the nearest. To test the LONG side we instead rise cleanly from just above the block."""
    last_close = rows[-1][3]
    return {"open": ob[0] * 1.002, "high": ob[0] * 1.02, "low": ob[0] * 1.0, "last": ob[0] * 1.018, "volume": 3e5}, last_close


def test_xray_row_plan_rank_and_checks():
    rows, ob = uptrend_with_block()
    df = bars(rows)
    q, _ = _retrace_quote(rows, ob)
    r = D.xray_row("TEST", df, q, index_up=True, index_ret20=0.0)
    assert r["live"] is True and r["score"] > 0 and r["bias"] == "LONG"
    b, p = r["block"], r["plan"]
    assert b["side"] == "LONG" and b["top"] == pytest.approx(ob[0], rel=1e-3)
    risk = p["entry"] - p["stop"]
    assert p["tp1"] == pytest.approx(p["entry"] + risk, abs=0.02)
    assert p["tp3"] == pytest.approx(p["entry"] + 3 * risk, abs=0.03)
    # rank = |score| x (0.55 + 0.45 x closeness), closeness = 1 - distance/3 ATR
    prox = max(0.0, 1 - b["distance_atr"] / 3)
    assert r["rank"] == pytest.approx(abs(r["score"]) * (0.55 + 0.45 * prox), abs=0.01)
    assert r["checks"]["index_aligned"] is True
    assert r["checks"]["oi_confirms"] is None  # no OI data: unknown, not failed
    known = [v for v in r["checks"].values() if v is not None]
    assert r["conviction"] == round(100 * sum(known) / len(known))
    assert r["rel_volume"] == pytest.approx(3.0)


def test_choppy_day_has_no_rank_but_still_shows_the_nearest_block():
    rows, ob = uptrend_with_block()
    df = bars(rows)
    o = ob[0] * 1.01
    q = {"open": o, "high": o * 1.01, "low": o * 0.99, "last": o * 1.002, "volume": 1e5}
    r = D.xray_row("TEST", df, q)
    assert r["score"] == 0 and r["bias"] is None and r["rank"] == 0
    assert r["block"] is not None and r["plan"] is not None


def test_end_of_day_view_uses_the_last_bar():
    rows, _ = uptrend_with_block()
    r = D.xray_row("TEST", bars(rows))
    assert r["live"] is False and r["as_of"] == str(bars(rows).index[-1])[:10]


def test_desk_board_and_setups(monkeypatch):
    rows, ob = uptrend_with_block()
    df = bars(rows)
    q, _ = _retrace_quote(rows, ob)
    weak = dict(q, last=q["open"] * 1.004, high=q["open"] * 1.005)
    flat = {"open": 100, "high": 101, "low": 99, "last": 100.2}
    data = {"AAA": df, "BBB": df, "CCC": df}
    quotes = {"AAA": q, "BBB": weak, "CCC": flat}
    monkeypatch.setattr("src.alphadesk.index_lists.members", lambda u: [{"symbol": s} for s in data])
    market = {"nifty": {"available": True, "above_200dma": True, "ret20_pct": 1.0},
              "banknifty": {"available": False}, "vix": {"available": True, "last": 25.0, "change_pct": 2.0}}
    out = D.desk("nifty200", loader=lambda syms, years: {s: data[s] for s in syms}, quotes=quotes, market=market,
                 oi={}, bans=["CCC"])
    assert out["universe"] == "nifty200" and out["source"] == "kite"
    assert [r["symbol"] for r in out["bullish"]] == ["AAA", "BBB"]
    assert out["market"]["counts"]["choppy"] == 1
    assert {r["symbol"] for r in out["setups"]} <= {"AAA", "BBB"} and out["setups"]
    assert all(r.get("setup_order") is not None for r in out["setups"] if r["bias"] == "LONG")
    assert "Volatility is high" in out["market"]["vix_note"]
    ccc = next(r for r in out["rows"] if r["symbol"] == "CCC")
    assert ccc["flags"]["ban"] is True
    assert out["cannot_predict"]


def test_fno_falls_back_to_nifty200(monkeypatch):
    rows, _ = uptrend_with_block()
    df = bars(rows)
    monkeypatch.setattr("src.alphadesk.index_lists.members", lambda u: [{"symbol": "AAA"}])
    out = D.desk("fno", loader=lambda syms, years: {"AAA": df}, quotes={}, market={"nifty": {}}, oi={}, bans=None)
    assert out["asked"] == "fno" and out["universe"] == "nifty200" and out["source"] == "nse_eod"


def test_chart_payload_has_blocks_levels_and_row():
    rows, ob = uptrend_with_block()
    df = bars(rows)
    out = D.chart_payload("TEST", df)
    assert out["candles"][-1]["time"] == str(df.index[-1])[:10]
    longs = [b for b in out["blocks"] if b["side"] == "LONG"]
    assert longs and longs[-1]["status"] == "waiting"
    assert {"50", "200"} <= set(out["sma"])
    assert out["row"]["symbol"] == "TEST"


def test_block_status_broken():
    rows, ob = uptrend_with_block()
    rows = rows + [(ob[2] * 0.99, ob[2] * 0.995, ob[2] * 0.95, ob[2] * 0.96)]  # gap down and close below the block
    df = bars(rows)
    out = D.chart_payload("TEST", df)
    last_long = [b for b in out["blocks"] if b["side"] == "LONG"][-1]
    assert last_long["status"] == "broken"


def test_routes(monkeypatch):
    from src.api.order_block_routes import register_order_block_routes

    app = FastAPI()
    register_order_block_routes(app, lambda: None)
    monkeypatch.setattr(D, "desk", lambda u: {"universe": u})
    monkeypatch.setattr(D, "chart", lambda s, i: {"symbol": s, "interval": i})
    c = TestClient(app)
    assert c.get("/api/desk/orderblock/desk").json()["data"] == {"universe": "fno"}
    assert c.get("/api/desk/orderblock/desk?universe=nope").status_code == 400
    assert c.get("/api/desk/orderblock/chart/reliance?interval=5m").json()["data"] == {"symbol": "RELIANCE", "interval": "5m"}
    assert c.get("/api/desk/orderblock/chart/RELIANCE?interval=1h").status_code == 422
    assert c.get("/api/desk/orderblock/chart/bad%20sym").status_code == 400


def test_setups_list_puts_bullish_places_calmest_first():
    def row(sym, bias, rank, atr, relv, score, hi, age):
        return {"symbol": sym, "bias": bias, "rank": rank, "plan": {"entry": 1}, "atr_pct": atr, "rel_volume": relv,
                "score": score if bias == "LONG" else -score, "from_52w_high_pct": hi, "block": {"age": age}}
    rows = [row("HOT", "LONG", 3.0, 4.0, 3.0, 3.0, -20.0, 1),     # big, loud, volatile move: listed last
            row("CALM", "LONG", 1.0, 1.0, 0.8, 1.0, -2.0, 6),     # calm, near its high, older block: listed first
            row("MID", "LONG", 2.0, 2.0, 1.5, 2.0, -10.0, 3),
            row("BEAR", "SHORT", 2.5, 3.0, 2.0, 2.5, -30.0, 2),
            row("NOPLAN", "LONG", 5.0, 1.0, 1.0, 5.0, 0.0, 9)]
    rows[-1]["plan"] = None
    out = D.setups_list(rows)
    assert [r["symbol"] for r in out] == ["CALM", "BEAR", "MID", "HOT"]  # bearish keeps its place by rank
    assert out[0]["setup_order"] > out[2]["setup_order"] > out[3]["setup_order"] and "setup_order" not in out[1]

"""Order blocks: detector (no look-ahead), levels, fills, board score, paper scan, board service, catalogue."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.alphadesk import board_paper
from src.alphadesk import order_blocks as OB


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("API_AUTH_KEY", raising=False)
    monkeypatch.delenv("VIBE_TRADING_API_KEY", raising=False)
    return tmp_path


def bars(rows, start="2024-01-01"):
    """rows: (open, high, low, close)"""
    idx = pd.bdate_range(start, periods=len(rows))
    o, h, lo, c = (np.array([r[k] for r in rows], dtype=float) for k in range(4))
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": 1e5}, index=idx)


def uptrend_with_block(n_pre=230):
    """A slow uptrend (so the 200-day filter passes), a swing high, a down candle, a strong break, then a retrace
    into the down candle on the last bar."""
    rows = []
    p = 100.0
    for i in range(n_pre):
        p *= 1.002
        rows.append((p, p * 1.004, p * 0.996, p * 1.001))
    top = rows[-1][1]
    # swing high at k, then two lower bars
    rows.append((p, top * 1.02, p * 0.998, p * 1.01))  # k: the swing high
    hi = rows[-1][1]
    rows.append((p * 1.005, p * 1.008, p * 0.99, p * 0.995))
    rows.append((p * 0.995, p * 0.997, p * 0.98, p * 0.985))
    # the order block candle: a down close
    ob = (p * 0.985, p * 0.988, p * 0.97, p * 0.975)
    rows.append(ob)
    # impulse up that closes above the swing high
    rows.append((p * 0.976, hi * 1.03, p * 0.975, hi * 1.025))
    rows.append((hi * 1.025, hi * 1.05, hi * 1.02, hi * 1.04))
    return rows, ob


def test_find_blocks_finds_the_last_down_candle_without_look_ahead():
    rows, ob = uptrend_with_block()
    df = bars(rows)
    o, h, lo, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    blocks = [b for b in OB.find_blocks(o, h, lo, c) if b.side == "LONG"]
    b = blocks[-1]
    assert b.candle == len(rows) - 3 and b.formed == len(rows) - 2
    assert b.top == pytest.approx(ob[0]) and b.bottom == pytest.approx(ob[2])
    # the same block is found from data up to the break only
    cut = b.formed + 1
    early = [x for x in OB.find_blocks(o[:cut], h[:cut], lo[:cut], c[:cut]) if x.side == "LONG"][-1]
    assert early == b


def test_levels_and_risk_bounds():
    b = OB.Block("LONG", 10, 9, top=100.0, bottom=98.0, impulse_atr=2.0)
    lv = OB.levels(b, 2.0, 2.5)
    assert lv["entry"] == 100.0 and lv["stop"] == pytest.approx(97.6)
    assert lv["target"] == pytest.approx(100 + 2.5 * 2.4) and lv["r1"] == pytest.approx(102.4)
    assert OB.levels(b, 0.5, 1.5) is None  # risk 2.4 > 4 ATR
    s = OB.Block("SHORT", 10, 9, top=102.0, bottom=100.0, impulse_atr=2.0)
    lv = OB.levels(s, 2.0, 4.0)
    assert lv["entry"] == 100.0 and lv["stop"] == pytest.approx(102.4) and lv["target"] == pytest.approx(100 - 4 * 2.4)


def test_fill_rules():
    b = OB.Block("LONG", 10, 9, top=100.0, bottom=98.0, impulse_atr=2.0)
    assert OB.fill(b, 103, 104, 99.5, 97.6) == 100.0  # touch fills at the edge
    assert OB.fill(b, 99, 101, 98.5, 97.6) == 99  # gap into the zone fills at the open
    assert OB.fill(b, 97, 99, 96, 97.6) is None  # gap past the stop cancels
    assert OB.fill(b, 103, 104, 100.5, 97.6) is None


def test_strength_counts_only_clean_moves():
    assert OB.strength(100, 103, 99.5, 102.5, 2.0) == pytest.approx(1.25)
    assert OB.strength(100, 100.5, 97, 97.5, 2.0) == pytest.approx(-1.25)
    assert OB.strength(100, 102, 99, 101, 2.0) == 0.0  # up 2 vs down 1: not more than 2x
    assert OB.strength(100, 102, 99, 101, None) == 0.0


def test_todays_fills_and_board_row():
    rows, ob = uptrend_with_block()
    rows.append((rows[-1][3], rows[-1][3] * 1.001, ob[0] * 0.999, ob[0] * 1.002))  # retrace into the block
    df = bars(rows)
    fills = OB.todays_fills(df, True)
    assert len(fills) == 1 and fills[0]["side"] == "LONG" and fills[0]["entry"] == pytest.approx(ob[0])
    assert not fills[0]["same_day_stop"]
    assert OB.todays_fills(df, False) == []  # index below its 200-day average: no longs
    # a day later the order has been used up
    rows.append((ob[0], ob[0] * 1.01, ob[0] * 0.995, ob[0] * 1.005))
    assert OB.todays_fills(bars(rows), True) == []


def test_suggestion_and_board_ranking():
    rows, ob = uptrend_with_block()
    df = bars(rows)
    last = df["close"].iloc[-1]
    row = OB.suggestion("ABC", df, {"open": last, "high": last * 1.02, "low": last * 0.999, "last": last * 1.019}, True)
    assert row["side"] == "LONG" and row["score"] > 0
    assert row["block"]["top"] == pytest.approx(round(ob[0], 2))
    assert set(row["plans"]) == set(OB.PROFILES)
    assert row["plans"]["ob_low"]["rr"] == "1:1.5" and row["plans"]["ob_high"]["exit"] == "trail"
    assert 0 <= row["conviction"] <= 100
    flat = {**row, "symbol": "XYZ", "score": 0.0}
    weak = {**row, "symbol": "DEF", "score": 0.3}
    out = OB.board([weak, row, flat])
    assert [r["symbol"] for r in out["bullish"]] == ["ABC", "DEF"] and out["choppy"] == 1


def test_paper_scan_opens_one_trade_per_profile(home, monkeypatch, tmp_path):
    monkeypatch.setattr(board_paper, "_dir", lambda: tmp_path)
    monkeypatch.setattr("src.alphadesk.index_lists.members", lambda u: [{"symbol": "ABC"}])
    rows, ob = uptrend_with_block()
    rows.append((rows[-1][3], rows[-1][3] * 1.001, ob[0] * 0.999, ob[0] * 1.002))
    df = bars(rows)
    for sid in OB.PROFILES:
        res = OB.paper_scan(sid, loader=lambda syms, years: {"ABC": df}, idx_up=True)
        assert len(res["opened"]) == 1, res
    trades = board_paper.list_trades()
    assert sorted(t["strategy_id"] for t in trades) == ["ob_high", "ob_low", "ob_medium"]
    by = {t["strategy_id"]: t for t in trades}
    risk = by["ob_low"]["entry"] - by["ob_low"]["stop"]
    assert by["ob_low"]["target"] == pytest.approx(by["ob_low"]["entry"] + 1.5 * risk, abs=0.02)
    assert by["ob_medium"]["plans"][0]["plan"] == "breakeven" and by["ob_high"]["plans"][0]["plan"] == "trail"
    # a second scan doesn't double up
    assert OB.paper_scan("ob_low", loader=lambda syms, years: {"ABC": df}, idx_up=True)["opened"] == []


def test_live_board_with_quotes(monkeypatch):
    monkeypatch.setattr("src.alphadesk.index_lists.members", lambda u: [{"symbol": "ABC"}, {"symbol": "XYZ"}])
    rows, ob = uptrend_with_block()
    df = bars(rows)
    last = float(df["close"].iloc[-1])
    quotes = {"ABC": {"open": last, "high": last * 1.03, "low": last * 0.999, "last": last * 1.028},
              "XYZ": {"open": last, "high": last * 1.01, "low": last * 0.99, "last": last}}
    out = OB.live_board("nifty200", loader=lambda s, y: {"ABC": df, "XYZ": df}, quotes=quotes, idx_up=True)
    assert out["source"] == "kite" and [r["symbol"] for r in out["bullish"]] == ["ABC"] and out["choppy"] == 1
    assert out["study"]["verdict"].startswith("Failed")


def test_catalogue_lists_the_profiles_paper_on_by_default(home):
    from src.alphadesk import strategies as S

    rows = {r["id"]: r for r in S.catalogue(False)["strategies"]}
    for sid in S.ORDER_BLOCK_IDS:
        r = rows[sid]
        assert r["paper"] is True and r["live_locked"] and r["live"] is False and r["last_test"]["gate"]["passed"] is False
        assert r["study"]["verdict"].startswith("Failed")
    S.set_paper("ob_low", False)
    assert S.paper_on("ob_medium") and not S.paper_on("ob_low")
    with pytest.raises(S.StrategyError):
        S.set_live("ob_medium", True)

"""The two r/Trading setups made mechanical: ORB + FVG, and the liquidity sweep -> 30m FVG retrace."""

from __future__ import annotations

from datetime import date

import numpy as np

from src.alphadesk.intraday import ict
from src.alphadesk.intraday.rules import BAR, OPEN_MIN, USABLE_BARS, Day


def _day(closes, d=date(2026, 11, 2), spread=0.6):
    c = np.array(closes, float)
    n = len(c)
    o = np.concatenate([[c[0]], c[:-1]])
    h = np.maximum(o, c) + spread
    l = np.minimum(o, c) - spread
    return Day(d, OPEN_MIN + BAR * np.arange(n), o, h, l, c, np.full(n, 1000.0))


def _flat(n, p=1000.0):
    return [p] * n


def test_orb_fvg_long_breakout_with_gap_outside_range():
    # range ~999.4-1000.6; then a jump: bar a ends 1001, bar b 1006, bar c 1010 -> low[c] > high[a]
    closes = _flat(3) + [1000.5, 1001.0, 1006.0, 1010.0] + list(np.linspace(1010, 1040, USABLE_BARS - 7))
    day = _day(closes)
    sig = ict.orb_fvg_signal(day)
    assert sig and sig.side == "long" and sig.stop < sig.entry
    t = ict.run_signal(day, sig, "TEST")
    assert t["reason"] == "target" and t["r_gross"] > 0.9 and t["r_net"] < t["r_gross"]


def test_orb_fvg_needs_a_gap_not_just_a_breakout():
    closes = _flat(3) + list(np.linspace(1000, 1012, USABLE_BARS - 3))  # smooth drift: overlapping bars, no gap
    assert ict.orb_fvg_signal(_day(closes, spread=2.0)) is None


def test_sweep_fvg_short_after_taking_yesterdays_high():
    prev = _day(_flat(USABLE_BARS, 1000.0), d=date(2026, 10, 30))          # PDH ~1000.6
    path = [1000.0] * 6 + [1004.0] * 6 + [1003.0] * 6 + [992.0] * 6 + [985.0] * 6 + [993.0] * 3
    path += list(np.linspace(993, 960, USABLE_BARS - len(path)))
    day = _day(path, spread=0.5)
    sig = ict.sweep_fvg_signal(day, prev)
    assert sig and sig.side == "short" and sig.stop > day.h[:sig.idx + 1].max() - 0.01
    t = ict.run_signal(day, sig, "TEST")
    assert t is not None and t["side"] == "SHORT"


def test_sweep_needs_a_sweep():
    prev = _day(_flat(USABLE_BARS, 1100.0), d=date(2026, 10, 30))
    assert ict.sweep_fvg_signal(_day(_flat(USABLE_BARS, 1000.0)), prev) is None  # never reaches 1100 or 1099


def test_random_twin_keeps_side_and_stop_distance():
    closes = _flat(3) + [1000.5, 1001.0, 1006.0, 1010.0] + list(np.linspace(1010, 1040, USABLE_BARS - 7))
    day = _day(closes)
    sig = ict.orb_fvg_signal(day)
    tw = ict.random_twin(day, sig, np.random.default_rng(1))
    assert tw.side == sig.side and abs(abs(tw.entry - tw.stop) / tw.entry - abs(sig.entry - sig.stop) / sig.entry) < 1e-3


def test_run_ict_on_a_store(tmp_path, monkeypatch):
    import pandas as pd

    from src.alphadesk import strategies_builtin as SB
    from src.alphadesk.intraday import bars as B

    (tmp_path / "bars").mkdir()
    monkeypatch.setattr(B, "intraday_dir", lambda: tmp_path)
    rng = np.random.default_rng(3)
    frames = []
    for k in range(30):
        d = pd.Timestamp("2026-09-01") + pd.offsets.BDay(k)
        idx = pd.date_range(d + pd.Timedelta(hours=9, minutes=15), periods=USABLE_BARS, freq="5min")
        c = 1000 * np.cumprod(1 + rng.normal(0, 0.003, USABLE_BARS))
        o = np.concatenate([[c[0]], c[:-1]])
        frames.append(pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999,
                                    "close": c, "volume": 1e5}, index=idx))
    pd.concat(frames).to_parquet(tmp_path / "bars" / "RELIANCE.parquet")
    for sid in ("ict_orb_fvg", "ict_sweep_fvg"):
        res = SB.run_ict(sid, 250, universe_key="nifty50")
        assert res["symbols_tested"] >= 1 and res["sessions"] == 30
        assert set(res["by_side"]) == {"LONG", "SHORT"} and "gate" in res

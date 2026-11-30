"""Strategy ranker for the screener's strategy picker."""
import numpy as np
import pandas as pd
import pytest

from src.alphadesk import strategy_rank as R


def _bars(n=400, seed=0, drift=0.0005):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n)
    close = 100 * np.exp(np.cumsum(drift + 0.012 * rng.standard_normal(n)))
    high = close * (1 + 0.006 * rng.random(n)); low = close * (1 - 0.006 * rng.random(n))
    open_ = np.r_[close[0], close[:-1]]
    vol = rng.integers(1e5, 5e5, n).astype(float)
    return pd.DataFrame({"open": open_, "high": np.maximum(high, open_), "low": np.minimum(low, open_), "close": close, "volume": vol}, index=idx)


def test_catalog_has_research_for_every_strategy():
    cat = R.catalog()
    assert {c["id"] for c in cat} == set(R.STRATEGIES)
    assert all(c["how"] and c["verdict"] for c in cat)


def test_rank_returns_sorted_ideas_with_valid_levels():
    bars = {f"S{i}": _bars(seed=i, drift=0.0004 * (i % 5)) for i in range(30)}
    bars["NIFTYBEES"] = _bars(seed=99)
    for sid in R.STRATEGIES:
        out = R.rank(sid, bars)
        scores = [r["score"] for r in out["ideas"]]
        assert scores == sorted(scores, reverse=True)
        for r in out["ideas"]:
            assert 0 < r["score"] <= 100
            if r["score"] == 100:
                assert r["stop"] < r["entry"] and r["risk_per_share"] > 0 and r["target_2r"] > r["entry"]
        assert out["market"]["benchmark"] == "NIFTYBEES"


def test_bb_dip_fires_on_a_sharp_drop_in_an_uptrend():
    df = _bars(seed=3, drift=0.0015)
    df.iloc[-1, df.columns.get_loc("close")] = df.close.iloc[-2] * 0.88
    df.iloc[-1, df.columns.get_loc("low")] = df.close.iloc[-1] * 0.995
    out = R.rank("STRAT_09_BB_DIP", {"X": df})
    assert out["ideas"] and out["ideas"][0]["score"] == 100
    assert out["ideas"][0]["entry_type"] == "limit"


def test_unknown_strategy_rejected():
    with pytest.raises(ValueError):
        R.rank("NOPE", {})

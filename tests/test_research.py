from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hats.research import (
    HORIZONS,
    HYPOTHESES,
    ResearchCostModel,
    benjamini_hochberg,
    block_bootstrap_ci,
    build_events,
    build_features,
    excursion_windows,
    first_passage,
    forward_returns,
    markdown_table,
    mean_ci,
    registry_json,
    t_stat_pvalue,
    verdict,
)
from hats.research.validation import rolling_windows, window_positions


def _frame(n: int = 400) -> pd.DataFrame:
    idx = pd.date_range("2024-01-05 07:00", periods=n, freq="5min", tz="UTC")
    rng = np.random.default_rng(7)
    close = 2100 + np.cumsum(rng.normal(0, 0.5, n))
    return pd.DataFrame({"open": close - 0.1, "high": close + 0.7, "low": close - 0.7, "close": close,
                         "volume": rng.integers(500, 2000, n).astype(float),
                         "volume_buy": rng.integers(200, 1200, n).astype(float),
                         "volume_sell": rng.integers(200, 1200, n).astype(float)}, index=idx)


def test_features_columns_and_no_future_leak() -> None:
    df = _frame()
    f1 = build_features(df)
    for col in ("atr", "ema_slope_atr", "kama_slope_atr", "efficiency_ratio", "vwap_z", "atr_pct_rank",
                "donchian_up", "rvol", "volume_imbalance", "cvd_slope", "gap_atr", "time_min"):
        assert col in f1.columns
    cut = 250
    df2 = df.copy()
    df2.iloc[cut:, :] = df2.iloc[cut:, :] * 1.05
    f2 = build_features(df2)
    for col in ("vwap_z", "rvol", "volume_imbalance", "cvd_slope", "ema_slope_atr", "efficiency_ratio"):
        a = f1[col].iloc[:cut].to_numpy(dtype=float)
        b = f2[col].iloc[:cut].to_numpy(dtype=float)
        np.testing.assert_allclose(a, b, equal_nan=True)


def test_events_registry_and_masks() -> None:
    df = _frame()
    f = build_features(df)
    ev = build_events(f)
    assert set(ev) == {h.id for h in HYPOTHESES}
    assert len(HYPOTHESES) >= 12
    for sides in ev.values():
        assert set(sides) == {"LONG", "SHORT"}
        for m in sides.values():
            assert m.dtype == bool and len(m) == len(f)
    reg = registry_json()
    assert all({"id", "name", "sides", "params", "event", "rationale"} <= set(r) for r in reg)


def test_forward_returns_enter_at_next_open() -> None:
    idx = pd.date_range("2024-01-05 07:00", periods=5, freq="5min", tz="UTC")
    df = pd.DataFrame({"open": [100, 101, 102, 103, 104], "close": [100.5, 102, 104, 103, 105],
                       "high": [101, 103, 105, 104, 106], "low": [99, 100, 101, 102, 103],
                       "volume": [1, 1, 1, 1, 1]}, index=idx)
    fwd = forward_returns(df, (1, 2))
    # h=1 at bar 0: entry open[1]=101, exit close[1]=102 -> +0.990099%
    assert fwd[1].iloc[0] == pytest.approx((102 / 101 - 1) * 100)
    # h=2 at bar 0: entry open[1]=101, exit close[2]=104
    assert fwd[2].iloc[0] == pytest.approx((104 / 101 - 1) * 100)
    assert np.isnan(fwd[1].iloc[-1])


def test_excursion_and_first_passage() -> None:
    high = np.array([100, 102, 108, 104, 101], dtype=float)
    low = np.array([99, 100, 103, 99, 98], dtype=float)
    maxv, argmax, minv, argmin = excursion_windows(high, low, 2)
    assert maxv[1] == 108 and argmax[1] == 1  # window bars 1..2
    assert minv[1] == 100
    res = first_passage(high, low, np.array([0]), np.array([101.0]), np.array([2.0]), h=3, k=1.0)
    # entry 101: up barrier 103 (touched at bar 2), down barrier 99 (touched at bar 3) -> up first
    assert res["p_up_first"] == 100.0 and res["p_down_first"] == 0.0


def test_statistics_helpers() -> None:
    vals = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    lo, hi = mean_ci(vals)
    assert lo < 3.0 < hi
    t, p = t_stat_pvalue(vals)
    assert t > 0 and 0 < p < 0.2
    blo, bhi = block_bootstrap_ci(vals, block=2, n_boot=200, seed=1)
    assert blo <= 3.0 <= bhi
    adj = benjamini_hochberg([0.01, 0.04, 0.03, 0.5])
    np.testing.assert_allclose(adj, [0.04, 0.05333333, 0.05333333, 0.5], rtol=1e-4)


def test_cost_model_full_round_trip() -> None:
    m = ResearchCostModel()
    c = m.round_trip_pct(2100.0)
    assert c == pytest.approx(0.05 + 2 * 0.5 / 2100 * 100, rel=1e-6)
    m2 = ResearchCostModel(spread_ticks=1)
    assert m2.round_trip_pct(2100.0) > c


def test_validation_windows_and_boundary() -> None:
    idx = pd.date_range("2024-01-01", "2024-12-31", freq="1h", tz="UTC")
    w = rolling_windows(idx, train_months=6, test_months=1)
    assert len(w) >= 5
    assert (w[0][2] == w[0][1]) and (w[1][2] > w[0][2])
    positions = np.arange(0, len(idx), 5)
    kept = window_positions(positions, idx, pd.Timestamp("2024-03-01", tz="UTC"),
                            pd.Timestamp("2024-04-01", tz="UTC"), horizon=24)
    assert len(kept) > 0
    end_excl = window_positions(positions, idx, pd.Timestamp("2024-03-01", tz="UTC"),
                                pd.Timestamp("2024-04-01", tz="UTC"), horizon=24)
    assert (idx[end_excl + 24] < pd.Timestamp("2024-04-01", tz="UTC")).all()


def test_reports_verdict_and_table() -> None:
    df = pd.DataFrame({"hypothesis": ["H01"], "side": ["LONG"], "horizon": [24], "n": [500],
                       "net": [0.10], "p_bh": [0.01]})
    assert verdict(df).startswith("EDGE CANDIDATE")
    df2 = df.assign(p_bh=0.2)
    assert verdict(df2) == "NO EDGE FOUND"
    md = markdown_table(df, ["hypothesis", "side", "net"], {"net"})
    assert "| H01 | LONG | 0.1000 |" in md
    assert "HORIZONS" and 24 in HORIZONS


def test_legacy_score_strategy_frozen() -> None:
    from hats.strategy import LegacyScoreStrategy

    df = _frame()
    strat = LegacyScoreStrategy()
    entries = strat.entries(df)
    assert set(entries) == {"LONG", "SHORT"}
    assert entries["LONG"].dtype == bool
    assert strat.entry_score == 65.0 and strat.confirmation_score == 75.0
    assert LegacyScoreStrategy.confirmation_weights()["ema_kama"] == 25.0


def test_align_series_and_h13_are_tz_safe() -> None:
    from hats.research import build_features
    from hats.research.features import align_series

    df = _frame(600)
    other_idx = pd.date_range("2024-01-05 07:00", periods=100, freq="15min", tz="UTC")
    series = pd.Series(np.arange(100, dtype=float), index=other_idx)
    out = align_series(df, series, other_idx, 15)
    assert len(out) == len(df) and out.notna().any()
    f = build_features(df)
    assert "trend_h4" in f.columns and "atr_rank_m15" in f.columns
    assert f["trend_h4"].isna().all()  # no h4 provided -> explicitly NaN (not zero-filled)

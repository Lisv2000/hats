from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hats.backtesting.walk_forward import (
    align_higher_tf_series,
    combine_scores,
    make_walk_forward_windows,
)


def test_make_walk_forward_windows() -> None:
    w = make_walk_forward_windows(100, train_bars=40, test_bars=20)
    assert len(w) == 3
    assert (w[0].train_start, w[0].train_end, w[0].test_start, w[0].test_end) == (0, 40, 40, 60)
    assert w[-1].test_end == 100
    w2 = make_walk_forward_windows(100, train_bars=40, test_bars=20, step_bars=10)
    assert len(w2) == 5
    assert w2[1].test_start == 50


def test_walk_forward_validation() -> None:
    with pytest.raises(ValueError):
        make_walk_forward_windows(10, train_bars=0, test_bars=5)
    assert make_walk_forward_windows(50, train_bars=40, test_bars=20) == []


def test_align_higher_tf_series_uses_only_closed_bars() -> None:
    idx = pd.date_range("2026-12-29 07:00", periods=12, freq="5min", tz="UTC")
    m15 = pd.Series([10.0, 20.0], index=pd.DatetimeIndex(
        [pd.Timestamp("2026-12-29 07:00", tz="UTC"), pd.Timestamp("2026-12-29 07:15", tz="UTC")]))
    out = align_higher_tf_series(m15, pd.Timedelta(minutes=15), idx)
    # the 07:00 15m bar closes at 07:15 -> available from 07:15 onward
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[2])
    assert out.iloc[3] == 10.0  # 07:15
    assert out.iloc[6] == 20.0  # 07:30
    assert out.iloc[-1] == 20.0


def test_align_empty() -> None:
    idx = pd.date_range("2026-12-29 07:00", periods=3, freq="5min", tz="UTC")
    empty = pd.Series(dtype=float)
    out = align_higher_tf_series(empty, pd.Timedelta(minutes=15), idx)
    assert out.isna().all()


def test_combine_scores() -> None:
    idx = pd.RangeIndex(3)
    a = pd.Series([80.0, 60.0, 50.0], index=idx)
    b = pd.Series([40.0, 80.0, 70.0], index=idx)
    out = combine_scores({"m5": a, "m15": b}, {"m5": 50, "m15": 50})
    assert out.tolist() == [60.0, 70.0, 60.0]
    out2 = combine_scores({"m5": a, "m15": b}, {"m5": 100, "m15": 0})
    assert out2.tolist() == [80.0, 60.0, 50.0]
    with pytest.raises(ValueError):
        combine_scores({"m5": a}, {"m5": 0})

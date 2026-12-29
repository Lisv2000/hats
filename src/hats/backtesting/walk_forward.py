"""Walk-forward splitting and helper to align higher-timeframe scores to a lower TF index."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class WalkForwardWindow:
    train_start: int
    train_end: int
    test_start: int
    test_end: int


def make_walk_forward_windows(
    n_bars: int, *, train_bars: int, test_bars: int, step_bars: int | None = None
) -> list[WalkForwardWindow]:
    """Rolling windows: train on [start, start+train), test on the next `test_bars`.

    step defaults to test_bars (non-overlapping test periods).
    """
    if train_bars <= 0 or test_bars <= 0:
        raise ValueError("train_bars and test_bars must be positive")
    step = step_bars or test_bars
    out: list[WalkForwardWindow] = []
    start = 0
    while start + train_bars + test_bars <= n_bars:
        tr_start, tr_end = start, start + train_bars
        te_start, te_end = tr_end, tr_end + test_bars
        out.append(WalkForwardWindow(tr_start, tr_end, te_start, te_end))
        start += step
    return out


def align_higher_tf_series(
    higher: pd.Series, higher_close_delta: pd.Timedelta, target_index: pd.DatetimeIndex
) -> pd.Series:
    """Forward-fill a higher-TF series onto a lower-TF index using only CLOSED bars.

    A higher-TF bar is available at target time t only if open_time + period <= t.
    """
    if len(higher) == 0:
        return pd.Series(np.nan, index=target_index, dtype=float)
    h_ns = pd.DatetimeIndex(higher.index).as_unit("ns").asi8
    available_at = h_ns + int(higher_close_delta.as_unit("ns").value)
    values = higher.to_numpy(dtype=float)
    t_ns = pd.DatetimeIndex(target_index).as_unit("ns").asi8
    pos = np.searchsorted(available_at, t_ns, side="right") - 1
    out = np.full(len(target_index), np.nan)
    valid = pos >= 0
    out[valid] = values[np.clip(pos[valid], 0, len(values) - 1)]
    return pd.Series(out, index=target_index, dtype=float)


def combine_scores(scores: dict[str, pd.Series], weights: dict[str, float]) -> pd.Series:
    """Weighted average of score series (weights are normalised)."""
    total_w = sum(abs(w) for w in weights.values())
    if total_w == 0:
        raise ValueError("weights sum to zero")
    result: pd.Series | None = None
    for name, w in weights.items():
        if w == 0:
            continue
        s = scores[name] * (w / total_w)
        result = s if result is None else result.add(s, fill_value=np.nan)
    assert result is not None
    return result

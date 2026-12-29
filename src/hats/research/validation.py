"""Time splits and rolling walk-forward helpers (no tuning on test windows)."""

from __future__ import annotations

import numpy as np
import pandas as pd

DISCOVERY_YEAR = 2024
VALIDATION_YEAR = 2025
RETRO_YEAR = 2026


def year_label(index: pd.DatetimeIndex) -> pd.Series:
    return pd.Series(index.year, index=index)


def year_mask(index: pd.DatetimeIndex, year: int) -> np.ndarray:
    return np.asarray(pd.DatetimeIndex(index).year == year)


def rolling_windows(index: pd.DatetimeIndex, train_months: int, test_months: int = 1) -> list[tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]]:
    """(train_start, train_end, test_start, test_end) monthly steps with NO overlap between windows."""
    out: list[tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]] = []
    start = index[0].normalize().replace(day=1)
    end = index[-1]
    cur = start
    while True:
        train_start = cur
        train_end = cur + pd.DateOffset(months=train_months)
        test_start = train_end
        test_end = test_start + pd.DateOffset(months=test_months)
        if test_end > end + pd.Timedelta(days=31):
            break
        out.append((train_start, train_end, test_start, test_end))
        cur = cur + pd.DateOffset(months=test_months)
    return out


def window_positions(positions: np.ndarray, index: pd.DatetimeIndex, start: pd.Timestamp,
                     end: pd.Timestamp, horizon: int) -> np.ndarray:
    """Signal positions inside [start, end) whose exit bar (i+horizon) does not cross `end`."""
    if len(positions) == 0:
        return positions
    times = index[positions]
    outside = np.asarray(times >= start) & np.asarray(times < end)
    fits = positions + horizon < len(index)
    ends = np.asarray(index[np.minimum(positions + horizon, len(index) - 1)] < end)
    keep = outside & fits & ends
    return np.asarray(positions[keep], dtype=np.int64)


def monthly_table(positions: np.ndarray, values: np.ndarray | None, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Per-month count and mean of `values` (net % per trade) for the given signal positions."""
    if len(positions) == 0 or values is None:
        return pd.DataFrame(columns=["month", "n", "mean"])
    months = index[positions].to_period("M").astype(str)
    df = pd.DataFrame({"month": months, "value": values})
    g = df.groupby("month")["value"].agg(["count", "mean"]).reset_index()
    g.columns = ["month", "n", "mean"]
    return g

"""MFE / MAE and time-to-MFE over the horizon window after a signal (entry = next bar open)."""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def excursion_windows(high: np.ndarray, low: np.ndarray, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per-bar aggregates of the next `h` bars (window starts at the bar itself)."""
    hw = sliding_window_view(high, h)
    lw = sliding_window_view(low, h)
    return hw.max(axis=1), hw.argmax(axis=1), lw.min(axis=1), lw.argmin(axis=1)


def excursion_summary(
    high: np.ndarray,
    low: np.ndarray,
    positions: np.ndarray,
    entry_price: np.ndarray,
    h: int,
    side: str,
) -> dict[str, float]:
    """MFE/MAE in % of entry and the mean time (bars) to MFE for the given signal positions."""
    if len(positions) == 0:
        return {"n": 0.0, "mfe_mean": 0.0, "mfe_median": 0.0, "mae_mean": 0.0, "mae_median": 0.0,
                "t_mfe_mean": 0.0, "share_mfe_gt_0": 0.0}
    maxv, argmax, minv, argmin = excursion_windows(high, low, h)
    pos = positions + 1  # the window starts at the entry bar (bar after the signal)
    ok = (pos >= 0) & (pos < len(maxv))
    if not ok.any():
        return {"n": 0.0, "mfe_mean": 0.0, "mfe_median": 0.0, "mae_mean": 0.0, "mae_median": 0.0,
                "t_mfe_mean": 0.0, "share_mfe_gt_0": 0.0}
    p = pos[ok]
    e = entry_price[ok]
    if side == "LONG":
        mfe = (maxv[p] - e) / e * 100.0
        mae = (minv[p] - e) / e * 100.0
        t_mfe = argmax[p] + 1.0
    else:
        mfe = (e - minv[p]) / e * 100.0
        mae = (e - maxv[p]) / e * 100.0
        t_mfe = argmin[p] + 1.0
    return {
        "n": float(len(p)),
        "mfe_mean": float(mfe.mean()),
        "mfe_median": float(np.median(mfe)),
        "mae_mean": float(mae.mean()),
        "mae_median": float(np.median(mae)),
        "t_mfe_mean": float(t_mfe.mean()),
        "share_mfe_gt_0": float((mfe > 0).mean() * 100.0),
    }

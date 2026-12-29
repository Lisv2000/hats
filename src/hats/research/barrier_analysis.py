"""First-passage (barrier) analysis: probability of touching +k*ATR before -k*ATR within h bars."""

from __future__ import annotations

import numpy as np

from hats.research.excursion import excursion_windows


def first_passage(
    high: np.ndarray,
    low: np.ndarray,
    positions: np.ndarray,
    entry_price: np.ndarray,
    atr_at_signal: np.ndarray,
    h: int,
    k: float = 1.0,
) -> dict[str, float]:
    """Probabilities (in %) that the up-barrier or the down-barrier is touched first."""
    if len(positions) == 0:
        return {"n": 0.0, "p_up_first": 0.0, "p_down_first": 0.0, "p_timeout": 0.0}
    maxv, argmax, minv, argmin = excursion_windows(high, low, h)
    pos = positions + 1
    ok = (pos >= 0) & (pos < len(maxv)) & np.isfinite(atr_at_signal) & (atr_at_signal > 0)
    if not ok.any():
        return {"n": 0.0, "p_up_first": 0.0, "p_down_first": 0.0, "p_timeout": 0.0}
    p = pos[ok]
    e = entry_price[ok]
    a = atr_at_signal[ok]
    hit_up = maxv[p] >= e + k * a
    hit_dn = minv[p] <= e - k * a
    big = np.iinfo(np.int64).max
    t_up = np.where(hit_up, argmax[p], big)
    t_dn = np.where(hit_dn, argmin[p], big)
    up_first = hit_up & (t_up < t_dn)  # ties count as down-first (conservative for LONG)
    dn_first = hit_dn & ~up_first
    none = ~hit_up & ~hit_dn
    n = float(len(p))
    return {"n": n, "p_up_first": float(up_first.mean() * 100.0),
            "p_down_first": float(dn_first.mean() * 100.0), "p_timeout": float(none.mean() * 100.0)}

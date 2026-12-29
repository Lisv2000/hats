"""Cross-market synchronization: as-of join by availability time (never future join)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd


def asof_available(primary_index: pd.DatetimeIndex, secondary: pd.Series, delay: pd.Timedelta) -> pd.Series:
    """For each primary timestamp t take the LAST secondary bar whose open_time + delay <= t."""
    if len(secondary) == 0:
        return pd.Series(np.nan, index=primary_index, dtype=float)
    sec_ns = pd.DatetimeIndex(secondary.index).as_unit("ns").asi8 + int(delay.as_unit("ns").value)
    tgt = pd.DatetimeIndex(primary_index).as_unit("ns").asi8
    pos = np.searchsorted(sec_ns, tgt, side="right") - 1
    vals = secondary.to_numpy(dtype=float)
    out = np.full(len(tgt), np.nan)
    ok = pos >= 0
    out[ok] = vals[np.clip(pos[ok], 0, len(vals) - 1)]
    return pd.Series(out, index=primary_index)


def stale_mask(primary_index: pd.DatetimeIndex, secondary: pd.Series, delay: pd.Timedelta,
               max_staleness: pd.Timedelta) -> pd.Series:
    """True where the last available secondary bar is older than `max_staleness`."""
    if len(secondary) == 0:
        return pd.Series(True, index=primary_index)
    sec_ns = pd.DatetimeIndex(secondary.index).as_unit("ns").asi8 + int(delay.as_unit("ns").value)
    tgt = pd.DatetimeIndex(primary_index).as_unit("ns").asi8
    pos = np.searchsorted(sec_ns, tgt, side="right") - 1
    age = np.full(len(tgt), np.iinfo(np.int64).max, dtype=np.int64)
    ok = pos >= 0
    age[ok] = tgt[ok] - sec_ns[pos[ok]]
    return pd.Series(age > int(max_staleness.as_unit("ns").value), index=primary_index)


def sync_check(primary_index: pd.DatetimeIndex, secondary: pd.Series, delay: pd.Timedelta,
               max_staleness: pd.Timedelta) -> dict[str, float]:
    aligned = asof_available(primary_index, secondary, delay)
    stale = stale_mask(primary_index, secondary, delay, max_staleness)
    return {"bars": float(len(primary_index)), "aligned_share": float(aligned.notna().mean()),
            "stale_share": float(stale.mean())}


def pick_contract(series_by_contract: Sequence[str], bar_time: pd.Timestamp, expiry: Sequence[pd.Timestamp]) -> str:
    """Front contract selection: nearest non-expired contract at `bar_time` (roll on expiry date)."""
    pairs = sorted(zip(expiry, series_by_contract, strict=False))
    for exp, sym in pairs:
        if bar_time < exp:
            return sym
    return pairs[-1][1] if pairs else ""

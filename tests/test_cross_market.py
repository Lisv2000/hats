from __future__ import annotations

import numpy as np
import pandas as pd

from hats.market_data.cross_market import asof_available, pick_contract, stale_mask, sync_check


def _sec(n: int) -> pd.Series:
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    return pd.Series(np.arange(n, dtype=float), index=idx)


def test_asof_no_future_join() -> None:
    prim = pd.date_range("2026-12-29 07:00", periods=6, freq="5min", tz="UTC")
    sec = pd.Series([10.0, 20.0], index=pd.DatetimeIndex([prim[1], prim[3]]))
    delay = pd.Timedelta(minutes=5)
    out = asof_available(prim, sec, delay)
    assert np.isnan(out.iloc[0]) and np.isnan(out.iloc[1])  # bar at 07:05 is available only at 07:10
    assert out.iloc[2] == 10.0 and out.iloc[3] == 10.0
    assert out.iloc[4] == 20.0 and out.iloc[5] == 20.0


def test_stale_mask_and_sync_check() -> None:
    prim = pd.date_range("2026-12-29 07:00", periods=10, freq="5min", tz="UTC")
    sec = pd.Series([1.0, 2.0], index=pd.DatetimeIndex([prim[0], prim[1]]))
    stale = stale_mask(prim, sec, pd.Timedelta(minutes=5), pd.Timedelta(minutes=15))
    assert stale.iloc[3] is np.False_ or bool(stale.iloc[3]) is False
    assert bool(stale.iloc[-1]) is True
    rep = sync_check(prim, sec, pd.Timedelta(minutes=5), pd.Timedelta(minutes=15))
    assert rep["bars"] == 10 and 0 < rep["aligned_share"] <= 1


def test_pick_contract_rolls_on_expiry() -> None:
    exp = [pd.Timestamp("2026-03-20", tz="UTC"), pd.Timestamp("2026-06-19", tz="UTC")]
    syms = ["SiH6", "SiM6"]
    assert pick_contract(syms, pd.Timestamp("2026-03-19", tz="UTC"), exp) == "SiH6"
    assert pick_contract(syms, pd.Timestamp("2026-03-20", tz="UTC"), exp) == "SiM6"

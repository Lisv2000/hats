from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hats.strategy import (
    MANDATORY,
    WEIGHTS_M5,
    MarketRegime,
    component_signals,
    detect_regime,
    intermarket,
    mean_reversion,
    score_row,
    score_series,
    trend_following,
    volatility_breakout,
)


def frame(n: int = 200, drift: float = 0.0, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = 2168 + np.cumsum(rng.normal(drift, 1.0, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0, 0.8, n)
    low = np.minimum(open_, close) - rng.uniform(0, 0.8, n)
    vol = rng.integers(500, 1500, n).astype(float)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": vol,
         "volume_buy": vol * 0.55, "volume_sell": vol * 0.45},
        index=idx,
    )


def test_regime_series_values_and_index() -> None:
    df = frame(300, drift=0.4)
    r = detect_regime(df, min_duration=3)
    assert r.index.equals(df.index)
    allowed = {m.value for m in MarketRegime}
    assert set(r.unique()) <= allowed
    assert (r == MarketRegime.TREND_UP).sum() > 0


def test_regime_hysteresis_min_duration() -> None:
    df = frame(120, drift=0.5)
    r1 = detect_regime(df, min_duration=1)
    r5 = detect_regime(df, min_duration=5)
    assert r1.index.equals(r5.index)
    # stronger hysteresis cannot produce more switches than weak hysteresis
    assert (r5 != r5.shift(1)).sum() <= (r1 != r1.shift(1)).sum()


def test_component_signals_columns_and_ranges() -> None:
    df = frame(200)
    sig = component_signals(df)
    for col in ("vwap", "ema_kama", "cvd", "rvol", "adx_dmi", "basis", "breadth"):
        assert col in sig.columns
    for col in ("vwap", "ema_kama", "cvd", "adx_dmi"):
        vals = sig[col].dropna()
        assert len(vals) > 0
        assert vals.between(-1.0001, 1.0001).all()


def test_score_series_extremes_and_blocking() -> None:
    idx = pd.RangeIndex(4)
    all_long = pd.DataFrame({c: [1.0, 1.0, np.nan, 1.0] for c in WEIGHTS_M5}, index=idx)
    all_long.loc[2, "vwap"] = np.nan  # mandatory missing
    long_score = score_series(all_long, WEIGHTS_M5, "LONG")
    assert long_score.iloc[0] == pytest.approx(100.0)
    assert pd.isna(long_score.iloc[2])
    short_score = score_series(all_long, WEIGHTS_M5, "SHORT")
    assert short_score.iloc[0] == pytest.approx(0.0)

    partial = pd.DataFrame(
        {c: [np.nan] for c in WEIGHTS_M5}, index=pd.RangeIndex(1)
    )
    partial["vwap"] = [1.0]
    for c in MANDATORY:
        if c == "vwap" or c in partial and c != "vwap":
            continue
    for c in ("ema_kama", "cvd", "rvol", "adx_dmi"):
        partial[c] = [0.0]
    s = score_series(partial, WEIGHTS_M5, "LONG")
    # optional (basis/breadth) missing -> weights renormalised over the 5 mandatory items
    expected = (1.0 * 20 + 0.5 * (15 + 20 + 15 + 5)) / (20 + 15 + 20 + 15 + 5) * 100
    assert s.iloc[0] == pytest.approx(round(expected, 2), abs=1e-6)


def test_score_row_matches_series() -> None:
    row: dict[str, float | None] = {"vwap": 1.0, "ema_kama": 1.0, "cvd": 1.0, "rvol": 1.0, "adx_dmi": 1.0}
    assert score_row(row, WEIGHTS_M5, "LONG") == pytest.approx(100.0)
    assert score_row({**row, "vwap": None}, WEIGHTS_M5, "LONG") is None


def test_mean_reversion_trigger_on_drop() -> None:
    n = 120
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = np.r_[np.full(100, 2200.0), 2200 - np.cumsum(np.full(20, 3.0))]
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                       "volume": np.full(n, 1000.0)}, index=idx)
    res = mean_reversion(df, rsi_os=30, rsi_ob=70)
    assert bool(res.long.any())
    assert not bool(res.short.any())


def test_trend_following_triggers_in_uptrend() -> None:
    n = 150
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = np.arange(1.0, n + 1) + 2100
    df = pd.DataFrame({"open": close - 0.5, "high": close + 0.5, "low": close - 1.0, "close": close,
                       "volume": np.r_[np.full(n - 1, 1000.0), 5000.0], "volume_buy": np.full(n, 800.0),
                       "volume_sell": np.full(n, 200.0)}, index=idx)
    res = trend_following(df)
    assert bool(res.long.iloc[-1]) is True
    assert bool(res.short.iloc[-1]) is False


def test_volatility_breakout_runs_and_flags_breakout() -> None:
    n = 160
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    rng = np.random.default_rng(5)
    close = np.r_[2100 + rng.normal(0, 1.0, 80),
                  2100 + rng.normal(0, np.linspace(0.6, 0.03, 79))]
    close = np.r_[close, close.max() + 8.0]
    df = pd.DataFrame({"open": close - 0.1, "high": close + 0.2, "low": close - 0.2, "close": close,
                       "volume": np.r_[np.full(n - 1, 500.0), 8000.0]}, index=idx)
    res = volatility_breakout(df)
    assert bool(res.long.iloc[-1]) is True


def test_intermarket_trigger() -> None:
    idx = pd.date_range("2026-12-29 07:00", periods=80, freq="5min", tz="UTC")
    index_close = pd.Series(2100 + np.sin(np.arange(80) / 6.0) * 3.0, index=idx)
    futures_close = pd.Series(index_close.to_numpy() + 2.0, index=idx)
    futures_close.iloc[-1] = index_close.iloc[-1] - 20.0  # deep discount
    res = intermarket(index_close.to_frame("close"), futures_close, breadth=None, z_threshold=1.5)
    assert bool(res.long.iloc[-1]) is True

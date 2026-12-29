from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hats.indicators import (
    adx,
    atr,
    bollinger,
    choppiness,
    cvd_proxy,
    donchian,
    ema,
    kama,
    keltner,
    macd,
    momentum,
    roc,
    rsi,
    rvol,
    sma,
    stochastic_rsi,
    true_range,
    volume_profile,
    vwap,
)


@pytest.fixture
def ohlcv() -> pd.DataFrame:
    n = 120
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    rng = np.random.default_rng(7)
    closes = 2168 + np.cumsum(rng.normal(0, 1.0, n))
    opens = np.r_[closes[0], closes[:-1]]
    highs = np.maximum(opens, closes) + rng.uniform(0, 1.0, n)
    lows = np.minimum(opens, closes) - rng.uniform(0, 1.0, n)
    volume = rng.integers(100, 1000, n).astype(float)
    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volume,
         "volume_buy": volume * 0.55, "volume_sell": volume * 0.45},
        index=idx,
    )


def test_sma_and_ema(ohlcv: pd.DataFrame) -> None:
    s = ohlcv["close"]
    assert sma(s, 10).iloc[-1] == pytest.approx(s.iloc[-10:].mean())
    e = ema(s, 10)
    assert e.iloc[8] != e.iloc[8]  # NaN before period
    assert not np.isnan(e.iloc[9])
    manual = s.ewm(span=10, adjust=False).mean()
    assert e.iloc[-1] == pytest.approx(manual.iloc[-1])


def test_true_range_and_atr(ohlcv: pd.DataFrame) -> None:
    tr = true_range(ohlcv["high"], ohlcv["low"], ohlcv["close"])
    assert (tr >= (ohlcv["high"] - ohlcv["low"])).all()
    a = atr(ohlcv["high"], ohlcv["low"], ohlcv["close"], 14)
    assert a.iloc[-1] > 0
    # constant range -> ATR equals range
    hi = pd.Series([10.0] * 30)
    lo = pd.Series([9.0] * 30)
    cl = pd.Series([9.5] * 30)
    assert atr(hi, lo, cl, 14).iloc[-1] == pytest.approx(1.0)


def test_rsi_bounds_and_extremes(ohlcv: pd.DataFrame) -> None:
    r = rsi(ohlcv["close"], 14).dropna()
    assert ((r >= 0) & (r <= 100)).all()
    up = pd.Series(np.arange(1.0, 60.0))
    assert rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(60.0, 1.0, -1.0))
    assert rsi(down, 14).iloc[-1] == pytest.approx(0.0, abs=1e-9)


def test_adx_and_dmi(ohlcv: pd.DataFrame) -> None:
    a, plus_di, minus_di = adx(ohlcv["high"], ohlcv["low"], ohlcv["close"], 14)
    valid = a.dropna()
    assert len(valid) > 0
    assert ((valid >= 0) & (valid <= 100)).all()
    up = pd.DataFrame({"high": np.arange(2.0, 80.0), "low": np.arange(1.0, 79.0), "close": np.arange(1.5, 79.5)})
    _, pdi, mdi = adx(up["high"], up["low"], up["close"], 14)
    assert pdi.iloc[-1] > mdi.iloc[-1]


def test_macd(ohlcv: pd.DataFrame) -> None:
    line, signal, hist = macd(ohlcv["close"])
    assert (line.dropna() - (ema(ohlcv["close"], 12) - ema(ohlcv["close"], 26)).dropna()).abs().max() < 1e-9
    assert (hist.dropna() - (line - signal).dropna()).abs().max() < 1e-9


def test_bollinger_and_keltner(ohlcv: pd.DataFrame) -> None:
    mid, up, lo, width = bollinger(ohlcv["close"], 20, 2.0)
    assert (up.dropna() >= mid.dropna()).all()
    assert (mid.dropna() >= lo.dropna()).all()
    assert width.dropna().gt(0).all()
    k_mid, k_up, k_lo = keltner(ohlcv["high"], ohlcv["low"], ohlcv["close"])
    assert (k_up.dropna() >= k_mid.dropna()).all() and (k_mid.dropna() >= k_lo.dropna()).all()


def test_donchian_excludes_signal_bar(ohlcv: pd.DataFrame) -> None:
    up, lo = donchian(ohlcv["high"], ohlcv["low"], 20)
    i = 50
    assert up.iloc[i] == pytest.approx(ohlcv["high"].iloc[i - 20 : i].max())
    assert lo.iloc[i] == pytest.approx(ohlcv["low"].iloc[i - 20 : i].min())


def test_kama_and_roc_momentum(ohlcv: pd.DataFrame) -> None:
    k = kama(ohlcv["close"], 10)
    assert np.isnan(k.iloc[3]) and not np.isnan(k.iloc[-1])
    assert roc(ohlcv["close"], 5).iloc[-1] == pytest.approx(
        (ohlcv["close"].iloc[-1] / ohlcv["close"].iloc[-6] - 1) * 100
    )
    assert momentum(ohlcv["close"], 5).iloc[-1] == pytest.approx(
        ohlcv["close"].iloc[-1] - ohlcv["close"].iloc[-6]
    )


def test_stochastic_rsi_and_choppiness(ohlcv: pd.DataFrame) -> None:
    k, d = stochastic_rsi(ohlcv["close"], 14)
    assert k.dropna().between(0, 100).all()
    ch = choppiness(ohlcv["high"], ohlcv["low"], ohlcv["close"], 14).dropna()
    assert ch.between(0, 100).all()
    trend = pd.Series(np.arange(1.0, 200.0))
    assert choppiness(trend + 1, trend - 1, trend, 14).dropna().iloc[-1] < 30


def test_vwap_resets_per_session() -> None:
    idx = pd.date_range("2026-12-29 07:00", periods=4, freq="5min", tz="UTC")
    close = pd.Series([10.0, 20.0, 30.0, 40.0], index=idx)
    vol = pd.Series([1.0, 1.0, 1.0, 1.0], index=idx)
    session = pd.Series(["d1", "d1", "d2", "d2"], index=idx)
    v = vwap(close, vol, session)
    assert v.iloc[0] == pytest.approx(10.0)
    assert v.iloc[1] == pytest.approx(15.0)
    assert v.iloc[2] == pytest.approx(30.0)  # reset
    assert v.iloc[3] == pytest.approx(35.0)


def test_cvd_proxy_and_rvol(ohlcv: pd.DataFrame) -> None:
    cvd = cvd_proxy(ohlcv["volume_buy"], ohlcv["volume_sell"])
    assert cvd.iloc[-1] == pytest.approx(float((ohlcv["volume_buy"] - ohlcv["volume_sell"]).sum()))
    r = rvol(ohlcv["volume"], 20).dropna()
    assert len(r) > 0
    assert (r > 0).all()


def test_volume_profile(ohlcv: pd.DataFrame) -> None:
    vp = volume_profile(ohlcv["high"], ohlcv["low"], ohlcv["close"], ohlcv["volume"], bins=20)
    assert vp["val"] <= vp["poc"] <= vp["vah"]
    assert vp["val"] >= float(ohlcv["low"].min())
    assert vp["vah"] <= float(ohlcv["high"].max()) + 1e-9

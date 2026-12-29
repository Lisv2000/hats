"""Four strategy trigger generators (M5 logic; M15 confirmation is applied by the selector).

Each strategy returns boolean trigger Series (long/short). Triggers are *hypotheses* to be
validated by backtests; they use closed candles only (callers pass completed bars).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from hats.indicators import bollinger, donchian, ema, rsi, vwap
from hats.indicators.intermarket import basis_zscore


@dataclass(frozen=True)
class StrategySignals:
    name: str
    long: pd.Series
    short: pd.Series


def _rvol(df: pd.DataFrame, lookback: int = 20) -> pd.Series:
    v = df["volume"].astype(float)
    avg = v.shift(1).rolling(lookback, min_periods=5).mean().replace(0.0, np.nan)
    return (v / avg).fillna(1.0)


def trend_following(df: pd.DataFrame) -> StrategySignals:
    """Pullback to VWAP/EMA in an established trend (EMA9>EMA21, RVOL, CVD up)."""
    close = df["close"].astype(float)
    session = pd.Series(pd.Index(df.index).date, index=df.index)
    vw = vwap(close, df["volume"].astype(float), session)
    e9, e21 = ema(close, 9), ema(close, 21)
    rv = _rvol(df)
    if "volume_buy" in df and "volume_sell" in df:
        signed = (df["volume_buy"].astype(float) - df["volume_sell"].astype(float)).cumsum()
    else:
        signed = (np.sign(close.diff().fillna(0.0)) * df["volume"].astype(float)).cumsum()
    cvd_up = signed.diff().fillna(0.0) > 0
    long = (close > vw) & (e9 > e21) & (rv > 1.2) & cvd_up
    short = (close < vw) & (e9 < e21) & (rv > 1.2) & (~cvd_up)
    return StrategySignals("trend_following", long.fillna(False), short.fillna(False))


def mean_reversion(df: pd.DataFrame, rsi_os: float = 30.0, rsi_ob: float = 70.0) -> StrategySignals:
    """RSI extreme at a Bollinger band: return inside the channel is pending confirmation."""
    close = df["close"].astype(float)
    r = rsi(close, 14)
    _, upper, lower, _ = bollinger(close, 20, 2.0)
    long = (r < rsi_os) & (close <= lower)
    short = (r > rsi_ob) & (close >= upper)
    return StrategySignals("mean_reversion", long.fillna(False), short.fillna(False))


def volatility_breakout(df: pd.DataFrame, squeeze_lookback: int = 50) -> StrategySignals:
    """Donchian breakout (excludes the signal bar) with prior BB squeeze and RVOL."""
    close = df["close"].astype(float)
    up, lo = donchian(df["high"], df["low"], 20)
    _, upper, lower, width = bollinger(close, 20, 2.0)
    prior_width = width.shift(1)
    squeeze = prior_width < prior_width.rolling(squeeze_lookback, min_periods=10).median()
    rv = _rvol(df)
    long = (close > up) & squeeze & (rv > 1.5)
    short = (close < lo) & squeeze & (rv > 1.5)
    return StrategySignals("volatility_breakout", long.fillna(False), short.fillna(False))


def intermarket(
    index: pd.DataFrame,
    futures_close: pd.Series,
    breadth: pd.Series | None = None,
    z_threshold: float = 1.5,
) -> StrategySignals:
    """Basis Z-score extremes (futures premium/discount) with optional breadth filter."""
    closes = index["close"].astype(float).reindex(futures_close.index)
    basis = futures_close.astype(float) - closes
    z = basis_zscore(basis, 60)
    cond_long = z < -z_threshold
    cond_short = z > z_threshold
    if breadth is not None:
        br = breadth.astype(float).reindex(futures_close.index)
        cond_long = cond_long & (br > 0.1)
        cond_short = cond_short & (br < -0.1)
    return StrategySignals("intermarket", cond_long.fillna(False), cond_short.fillna(False))

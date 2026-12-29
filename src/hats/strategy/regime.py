"""Market regime detection (STRATEGY_SPEC: ADX/DMI, ATR percentile, choppiness, EMA slope).

The detector is hypothesis-driven: thresholds are initial guesses and must be validated
by backtests. Hysteresis: a regime switch is accepted only after it persists for
`min_duration` consecutive bars.
"""

from __future__ import annotations

from enum import StrEnum

import numpy as np
import pandas as pd

from hats.indicators.technical import adx, atr, choppiness, ema


class MarketRegime(StrEnum):
    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGE = "RANGE"
    BREAKOUT = "BREAKOUT"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    LOW_LIQUIDITY = "LOW_LIQUIDITY"
    TRANSITION = "TRANSITION"
    UNKNOWN = "UNKNOWN"


def _raw_regime(
    adx_v: float,
    atr_pct: float,
    chop: float,
    ema_fast: float,
    ema_slow: float,
    rvol_v: float,
    atr_hi: float,
    rvol_low: float,
) -> MarketRegime:
    if not np.isfinite(adx_v) or not np.isfinite(atr_pct):
        return MarketRegime.UNKNOWN
    if rvol_v < rvol_low:
        return MarketRegime.LOW_LIQUIDITY
    if atr_pct >= atr_hi:
        return MarketRegime.HIGH_VOLATILITY
    if adx_v >= 25.0 and np.isfinite(ema_fast) and np.isfinite(ema_slow):
        if ema_fast > ema_slow:
            return MarketRegime.TREND_UP
        if ema_fast < ema_slow:
            return MarketRegime.TREND_DOWN
    if adx_v < 20.0 and np.isfinite(chop) and chop > 61.8:
        return MarketRegime.RANGE
    return MarketRegime.TRANSITION


def detect_regime(
    df: pd.DataFrame,
    *,
    adx_period: int = 14,
    atr_period: int = 14,
    atr_window: int = 100,
    min_duration: int = 3,
    rvol_low: float = 0.3,
) -> pd.Series:
    """Return a Series of MarketRegime values indexed like `df` (columns: high/low/close/volume)."""
    high, low, close = df["high"], df["low"], df["close"]
    adx_v = adx(high, low, close, adx_period)[0]
    atr_v = atr(high, low, close, atr_period)
    atr_pct = atr_v / close
    atr_hi = atr_pct.rolling(atr_window, min_periods=20).quantile(0.9)
    chop = choppiness(high, low, close, adx_period)
    fast = ema(close, 9)
    slow = ema(close, 50)
    vol = df["volume"] if "volume" in df else pd.Series(1.0, index=df.index)
    rvol_v = vol / vol.shift(1).rolling(20, min_periods=5).mean().replace(0.0, np.nan)
    rvol_v = rvol_v.fillna(1.0)

    raw = [
        _raw_regime(adx_v.iloc[i], atr_pct.iloc[i], chop.iloc[i], fast.iloc[i], slow.iloc[i],
                    float(rvol_v.iloc[i]), float(atr_hi.iloc[i]) if np.isfinite(atr_hi.iloc[i]) else np.inf,
                    rvol_low)
        for i in range(len(df))
    ]
    # hysteresis: accept a switch only when the new raw regime persists min_duration bars
    out: list[MarketRegime] = []
    current = MarketRegime.UNKNOWN
    streak = 0
    pending = MarketRegime.UNKNOWN
    for r in raw:
        if r == current:
            pending, streak = r, 0
        else:
            if r == pending:
                streak += 1
            else:
                pending, streak = r, 1
            if streak >= min_duration:
                current = r
                pending, streak = r, 0
        out.append(current)
    return pd.Series(out, index=df.index, name="regime")

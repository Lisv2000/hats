"""Intermarket / cross-asset indicators: basis, breadth, weighted momentum, lead-lag, OI, funding."""

from __future__ import annotations

import numpy as np
import pandas as pd


def basis_spread(futures: pd.Series, index: pd.Series) -> pd.Series:
    """Basis = futures price - index value (both must be aligned on the same index)."""
    return futures.astype(float) - index.astype(float)


def basis_zscore(basis: pd.Series, window: int = 60) -> pd.Series:
    mean = basis.rolling(window, min_periods=window).mean()
    std = basis.rolling(window, min_periods=window).std(ddof=0).replace(0.0, np.nan)
    return (basis - mean) / std


def weighted_momentum(returns: pd.DataFrame, weights: pd.Series, normalize: bool = True) -> pd.Series:
    """Weighted sum of component returns per timestamp (weights aligned by column)."""
    w = weights.reindex(returns.columns).astype(float).fillna(0.0)
    if normalize and float(w.abs().sum()) > 0:
        w = w / float(w.abs().sum())
    return (returns.astype(float) * w).sum(axis=1)


def breadth_ratio(returns: pd.DataFrame) -> pd.Series:
    """(advancing - declining) / total per timestamp, in [-1, 1]."""
    total = returns.notna().sum(axis=1).replace(0, np.nan)
    adv = (returns > 0).sum(axis=1)
    dec = (returns < 0).sum(axis=1)
    return (adv - dec) / total


def pct_above_ma(prices: pd.DataFrame, window: int = 20) -> pd.Series:
    ma = prices.rolling(window, min_periods=window).mean()
    ratio = (prices > ma).sum(axis=1) / prices.notna().sum(axis=1).replace(0, np.nan)
    return ratio


def lead_lag(a: pd.Series, b: pd.Series, max_lag: int = 10) -> dict[str, float]:
    """Find lag (in bars) where corr(a.shift(lag), b) is maximal.

    Positive lag means `a` leads `b` (a's past values correlate with b today).
    """
    x = a.astype(float).reset_index(drop=True)
    y = b.astype(float).reset_index(drop=True)
    best_lag = 0
    best_corr = 0.0
    for lag in range(-max_lag, max_lag + 1):
        shifted = x.shift(lag)
        mask = shifted.notna() & y.notna()
        if int(mask.sum()) < 10:
            continue
        corr = float(np.corrcoef(shifted[mask].to_numpy(), y[mask].to_numpy())[0, 1])
        if abs(corr) > abs(best_corr):
            best_corr, best_lag = corr, lag
    return {"lag": float(best_lag), "corr": best_corr}


def delta_oi(open_interest: pd.Series) -> pd.Series:
    """Change of open interest (bar-to-bar)."""
    return open_interest.astype(float).diff()


def funding_rate_pct(swap_rate_per_contract: pd.Series, price: pd.Series, point_value: float = 10.0) -> pd.Series:
    """Daily funding (SWAPRATE, RUB per contract per day) as % of contract notional."""
    notional = price.astype(float) * float(point_value)
    return swap_rate_per_contract.astype(float) / notional.replace(0.0, np.nan) * 100.0

"""Technical indicators (pandas/numpy). Signals must use closed candles only.

Every function is pure: it takes Series/DataFrame and returns new Series/DataFrames
without mutating inputs. All formulas follow the definitions in STRATEGY_SPEC.md.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    return tr


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's Average True Range (RMA of True Range)."""
    tr = true_range(high, low, close)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's Relative Strength Index."""
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    out = out.where(avg_loss != 0.0, 100.0)
    out = out.where(~((avg_gain == 0.0) & (avg_loss == 0.0)), 50.0)
    return out


def adx(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Wilder's ADX with +DI and -DI."""
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    tr = true_range(high, low, close)
    atr_ = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    adx_ = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    return adx_, plus_di, minus_di


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def bollinger(
    series: pd.Series, period: int = 20, num_std: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    mid = sma(series, period)
    std = series.rolling(period, min_periods=period).std(ddof=0)
    upper = mid + num_std * std
    lower = mid - num_std * std
    width = (upper - lower) / mid
    return mid, upper, lower, width


def keltner(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 20, mult: float = 2.0, atr_period: int = 10
) -> tuple[pd.Series, pd.Series, pd.Series]:
    mid = ema(close, period)
    band = mult * atr(high, low, close, atr_period)
    return mid, mid + band, mid - band


def donchian(high: pd.Series, low: pd.Series, period: int = 20) -> tuple[pd.Series, pd.Series]:
    """Donchian channel that EXCLUDES the signal bar (shifted by 1)."""
    return high.rolling(period, min_periods=period).max().shift(1), low.rolling(
        period, min_periods=period
    ).min().shift(1)


def choppiness(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    tr = true_range(high, low, close)
    sum_tr = tr.rolling(period, min_periods=period).sum()
    hh = high.rolling(period, min_periods=period).max()
    ll = low.rolling(period, min_periods=period).min()
    rng = (hh - ll).replace(0.0, np.nan)
    ratio = (sum_tr / rng).astype(float)
    return pd.Series(100.0 * np.log10(ratio.to_numpy()) / np.log10(float(period)), index=high.index, dtype=float)


def kama(series: pd.Series, n: int = 10, fast: int = 2, slow: int = 30) -> pd.Series:
    """Kaufman Adaptive Moving Average (efficiency ratio based)."""
    change = (series - series.shift(n)).abs()
    volatility = series.diff().abs().rolling(n, min_periods=n).sum()
    er = (change / volatility.replace(0.0, np.nan)).fillna(0.0)
    fast_sc = 2.0 / (fast + 1.0)
    slow_sc = 2.0 / (slow + 1.0)
    sc = (er * (fast_sc - slow_sc) + slow_sc) ** 2
    values = series.to_numpy(dtype=float)
    sc_arr = sc.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    if len(values) == 0:
        return pd.Series(out, index=series.index)
    first_valid = n
    if first_valid < len(values):
        out[first_valid] = values[: first_valid + 1].mean()
        for i in range(first_valid + 1, len(values)):
            out[i] = out[i - 1] + sc_arr[i] * (values[i] - out[i - 1])
    return pd.Series(out, index=series.index)


def roc(series: pd.Series, period: int = 12) -> pd.Series:
    return (series / series.shift(period) - 1.0) * 100.0


def momentum(series: pd.Series, period: int = 10) -> pd.Series:
    return series - series.shift(period)


def stochastic_rsi(series: pd.Series, period: int = 14, k: int = 3, d: int = 3) -> tuple[pd.Series, pd.Series]:
    r = rsi(series, period)
    low_min = r.rolling(period, min_periods=period).min()
    high_max = r.rolling(period, min_periods=period).max()
    stoch = 100.0 * (r - low_min) / (high_max - low_min).replace(0.0, np.nan)
    k_line = stoch.rolling(k, min_periods=k).mean()
    d_line = k_line.rolling(d, min_periods=d).mean()
    return k_line, d_line


def vwap(close: pd.Series, volume: pd.Series, session: pd.Series) -> pd.Series:
    """Session-reset VWAP; `session` marks the trading day (any hashable labels)."""
    typical = close
    pv = (typical * volume).groupby(session).cumsum()
    v = volume.groupby(session).cumsum()
    return pv / v.replace(0.0, np.nan)


def anchored_vwap(close: pd.Series, volume: pd.Series, anchor_index: int) -> pd.Series:
    """VWAP anchored at a position (e.g. first fill); NaN before the anchor."""
    pv = (close * volume).cumsum()
    v = volume.cumsum()
    out = pv / v.replace(0.0, np.nan)
    return out.where(out.index >= anchor_index) if isinstance(out.index, pd.RangeIndex) else out.iloc[anchor_index:]


def cvd_proxy(volume_buy: pd.Series, volume_sell: pd.Series) -> pd.Series:
    """Cumulative volume delta from candle aggressor split (proxy, not true tick CVD)."""
    return (volume_buy - volume_sell).fillna(0.0).cumsum()


def rvol(volume: pd.Series, lookback: int = 20) -> pd.Series:
    """Relative volume vs rolling average of previous bars (shifted to exclude current)."""
    avg = volume.shift(1).rolling(lookback, min_periods=lookback).mean()
    return volume / avg.replace(0.0, np.nan)


def volume_profile(
    high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series, bins: int = 20, value_area: float = 0.70
) -> dict[str, float]:
    """Simple session volume profile -> POC / VAH / VAL."""
    if len(close) == 0:
        return {"poc": float("nan"), "vah": float("nan"), "val": float("nan")}
    lo = float(low.min())
    hi = float(high.max())
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return {"poc": float("nan"), "vah": float("nan"), "val": float("nan")}
    edges = np.linspace(lo, hi, bins + 1)
    idx = np.clip(np.digitize(close.to_numpy(dtype=float), edges) - 1, 0, bins - 1)
    hist = np.zeros(bins)
    np.add.at(hist, idx, volume.to_numpy(dtype=float))
    poc_bin = int(np.argmax(hist))
    total = hist.sum()
    included = {poc_bin}
    acc = hist[poc_bin]
    left = poc_bin - 1
    right = poc_bin + 1
    while acc < total * value_area and (left >= 0 or right < bins):
        left_val = hist[left] if left >= 0 else -1.0
        right_val = hist[right] if right < bins else -1.0
        if right_val >= left_val and right < bins:
            included.add(right)
            acc += hist[right]
            right += 1
        elif left >= 0:
            included.add(left)
            acc += hist[left]
            left -= 1
        else:
            break
    return {
        "poc": float((edges[poc_bin] + edges[poc_bin + 1]) / 2.0),
        "vah": float(edges[max(included) + 1]),
        "val": float(edges[min(included)]),
    }


def supertrend(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 10, multiplier: float = 3.0
) -> tuple[pd.Series, pd.Series]:
    """SuperTrend: returns (line, direction) where direction is +1 (up) / -1 (down)."""
    hl2 = (high + low) / 2.0
    a = atr(high, low, close, period)
    upper = (hl2 + multiplier * a).to_numpy(dtype=float)
    lower = (hl2 - multiplier * a).to_numpy(dtype=float)
    c = close.to_numpy(dtype=float)
    n = len(c)
    final_upper = np.full(n, np.nan)
    final_lower = np.full(n, np.nan)
    direction = np.zeros(n)
    line = np.full(n, np.nan)
    for i in range(n):
        if not (np.isfinite(upper[i]) and np.isfinite(lower[i])):
            continue
        if i == 0 or not np.isfinite(final_upper[i - 1]):
            final_upper[i] = upper[i]
            final_lower[i] = lower[i]
            direction[i] = 1.0 if c[i] >= hl2.iloc[i] else -1.0
        else:
            final_upper[i] = (
                upper[i] if (upper[i] < final_upper[i - 1] or c[i - 1] > final_upper[i - 1])
                else final_upper[i - 1]
            )
            final_lower[i] = (
                lower[i] if (lower[i] > final_lower[i - 1] or c[i - 1] < final_lower[i - 1])
                else final_lower[i - 1]
            )
            if c[i] > final_upper[i - 1]:
                direction[i] = 1.0
            elif c[i] < final_lower[i - 1]:
                direction[i] = -1.0
            else:
                direction[i] = direction[i - 1]
        line[i] = final_lower[i] if direction[i] > 0 else final_upper[i]
    idx = close.index
    return pd.Series(line, index=idx), pd.Series(direction, index=idx)

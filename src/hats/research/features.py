"""Research features. Every feature at bar t uses data <= t only (verified by tests).

Volume-dependent features require volume_buy / volume_sell; missing values are NOT filled
silently — the row keeps NaN and metrics skip it (marked in DATA_QUALITY_REPORT).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from hats.indicators import adx, atr, donchian, ema, kama, rsi, vwap


def efficiency_ratio(close: pd.Series, n: int = 20) -> pd.Series:
    change = (close - close.shift(n)).abs()
    path = close.diff().abs().rolling(n).sum()
    return (change / path.replace(0.0, np.nan)).clip(0.0, 1.0)


def session_vwap_zscore(df: pd.DataFrame, window: int = 96) -> pd.Series:
    session = pd.Series(pd.Index(df.index).date, index=df.index)
    vw = vwap(df["close"].astype(float), df["volume"].astype(float), session)
    dev = df["close"].astype(float) - vw
    sd = dev.rolling(window, min_periods=20).std(ddof=0).replace(0.0, np.nan)
    return (dev / sd).clip(-4.0, 4.0)


def rvol_by_session(df: pd.DataFrame, lookback_days: int = 20) -> pd.Series:
    """Volume relative to the same time-of-day bucket averaged over the previous `lookback_days`."""
    idx = pd.DatetimeIndex(df.index)
    bucket = idx.hour * 60 + idx.minute
    vol = pd.Series(df["volume"].astype(float).to_numpy(), index=df.index)
    per_bucket = vol.shift(1).groupby(bucket).transform(
        lambda s: s.rolling(lookback_days, min_periods=5).mean())
    return (vol / per_bucket.replace(0.0, np.nan)).clip(0.0, 5.0)


def volume_imbalance(df: pd.DataFrame, window: int = 20) -> pd.Series:
    buy = df["volume_buy"].astype(float)
    sell = df["volume_sell"].astype(float)
    return ((buy - sell).rolling(window).sum() / (buy + sell).rolling(window).sum().replace(0.0, np.nan)).clip(-1.0, 1.0)


def cvd_slope_norm(df: pd.DataFrame, window: int = 20) -> pd.Series:
    """Net delta over `window` divided by total volume (share in [-1, 1])."""
    delta = df["volume_buy"].astype(float) - df["volume_sell"].astype(float)
    num = delta.rolling(window).sum()
    den = df["volume"].astype(float).rolling(window).sum().replace(0.0, np.nan)
    return (num / den).clip(-1.0, 1.0)


def daily_gap_atr(df: pd.DataFrame) -> pd.Series:
    """(day's first open - previous day's last close) / median ATR(14) of that day."""
    days = pd.Series(pd.Index(df.index).date, index=df.index)
    grp = df.groupby(days)
    day_open = grp["open"].first().astype(float)
    day_close = grp["close"].last().astype(float)
    gap = day_open - day_close.shift(1)
    atr_day = atr(df["high"].astype(float), df["low"].astype(float), df["close"].astype(float), 14) \
        .groupby(days).median().replace(0.0, np.nan)
    return days.map((gap / atr_day).clip(-6.0, 6.0)).astype(float)


def align_series(df: pd.DataFrame, series: pd.Series, other_index: pd.Index, minutes: int) -> pd.Series:
    """Align a higher-timeframe series to the M5 index; usable only after its bar closes."""
    ns = pd.DatetimeIndex(other_index).as_unit("ns").asi8 + int(pd.Timedelta(minutes=minutes).as_unit("ns").value)
    avail = pd.Series(series.to_numpy(dtype=float), index=pd.DatetimeIndex(ns, tz="UTC"))
    target = pd.DatetimeIndex(df.index).as_unit("ns")
    return pd.Series(avail.reindex(target, method="ffill").to_numpy(dtype=float), index=df.index)


def _align_tf(df: pd.DataFrame, other: pd.DataFrame, minutes: int, col: str, span: int = 50) -> pd.Series:
    """Trend flag of a higher timeframe, available only after its bar closes."""
    c = other["close"].astype(float)
    flag = (c > ema(c, span)).astype(float)
    return align_series(df, flag, other.index, minutes)


def volume_field_quality(df: pd.DataFrame) -> dict[str, float]:
    buy = df["volume_buy"].astype(float)
    sell = df["volume_sell"].astype(float)
    return {
        "rows": float(len(df)),
        "buy_notnull_share": float(buy.notna().mean()),
        "buy_positive_share": float((buy > 0).mean()),
        "sell_positive_share": float((sell > 0).mean()),
        "both_zero_share": float(((buy.fillna(0) + sell.fillna(0)) == 0).mean()),
    }


def build_features(df: pd.DataFrame, *, m15: pd.DataFrame | None = None,
                   h1: pd.DataFrame | None = None, h4: pd.DataFrame | None = None,
                   d1: pd.DataFrame | None = None) -> pd.DataFrame:
    """Feature frame for the M5 series (higher TF flags are forward-filled from closed bars)."""
    f = pd.DataFrame(index=df.index)
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    a = atr(high, low, close, 14).replace(0.0, np.nan)

    f["close"] = close
    f["open"] = df["open"].astype(float)
    f["high"] = high
    f["low"] = low
    f["volume"] = df["volume"].astype(float)
    f["atr"] = a
    f["ret1_atr"] = (close.diff() / a).clip(-10.0, 10.0)
    f["ema_slope_atr"] = (ema(close, 9).diff() / a).clip(-2.0, 2.0)
    f["kama_slope_atr"] = (kama(close, 10, 2, 30).diff() / a).clip(-2.0, 2.0)
    f["efficiency_ratio"] = efficiency_ratio(close, 20)
    adx_v, pdi, mdi = adx(high, low, close, 14)
    f["adx"] = adx_v
    f["plus_di"] = pdi
    f["minus_di"] = mdi
    f["vwap_z"] = session_vwap_zscore(df)
    f["atr_pct_rank"] = a.rolling(480, min_periods=60).rank(pct=True)
    up, dn = donchian(high, low, 20)
    f["donchian_up"] = up
    f["donchian_dn"] = dn
    f["donchian_pos"] = ((close - dn) / (up - dn).replace(0.0, np.nan)).clip(-1.0, 2.0)
    f["rvol"] = rvol_by_session(df)
    f["volume_imbalance"] = volume_imbalance(df)
    f["cvd_slope"] = cvd_slope_norm(df)
    f["rsi14"] = rsi(close, 14)
    f["gap_atr"] = daily_gap_atr(df)
    idx = pd.DatetimeIndex(df.index)
    f["time_min"] = idx.hour * 60 + idx.minute
    f["weekday"] = idx.day_of_week
    f["day"] = pd.Series(pd.Index(df.index).date, index=df.index).astype(str)
    f["trend_m15"] = np.nan
    f["trend_h1"] = np.nan
    f["trend_h4"] = np.nan
    f["trend_d1"] = np.nan
    f["atr_rank_m15"] = np.nan
    f["h4_range_pos"] = np.nan
    f["d1_range_pos"] = np.nan
    if m15 is not None:
        f["trend_m15"] = _align_tf(df, m15, 15, "trend_m15")
        a15 = atr(m15["high"].astype(float), m15["low"].astype(float), m15["close"].astype(float), 14).replace(0.0, np.nan)
        r15 = a15.rolling(240, min_periods=40).rank(pct=True)
        f["atr_rank_m15"] = align_series(df, r15, m15.index, 15)
    if h1 is not None:
        f["trend_h1"] = _align_tf(df, h1, 60, "trend_h1")
    if h4 is not None:
        f["trend_h4"] = _align_tf(df, h4, 240, "trend_h4")
        up4, dn4 = donchian(h4["high"].astype(float), h4["low"].astype(float), 20)
        pos4 = ((h4["close"].astype(float) - dn4) / (up4 - dn4).replace(0.0, np.nan)).clip(-1.0, 2.0)
        f["h4_range_pos"] = align_series(df, pos4, h4.index, 240)
    if d1 is not None:
        f["trend_d1"] = _align_tf(df, d1, 1440, "trend_d1")
        up1, dn1 = donchian(d1["high"].astype(float), d1["low"].astype(float), 20)
        pos1 = ((d1["close"].astype(float) - dn1) / (up1 - dn1).replace(0.0, np.nan)).clip(-1.0, 2.0)
        f["d1_range_pos"] = align_series(df, pos1, d1.index, 1440)
    return f

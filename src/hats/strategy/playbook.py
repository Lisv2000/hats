"""HATS Practical Trading System — три базовые стратегии и rule-based переключатель режима.

S1 Trend Following: EMA20/50 + ADX + DI (фильтр H1).
S2 Breakout: Donchian 20 + ATR-расширение + объём (фильтр H1).
S3 Mean Reversion: Bollinger (20, 2) + RSI 30/70 (только в диапазоне H1).
Adaptive: TREND / BREAKOUT / RANGE / UNCERTAIN по H1 ADX и волатильности M5.

Скоры 0..100 подаются в Unified Trading Core (run_backtest). Никакого ML.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def bollinger(s: pd.Series, n: int = 20, k: float = 2.0) -> tuple[pd.Series, pd.Series]:
    mid = s.rolling(n).mean()
    sd = s.rolling(n).std()
    return mid, sd


def donchian(df: pd.DataFrame, n: int = 20) -> tuple[pd.Series, pd.Series]:
    return df["high"].rolling(n).max().shift(1), df["low"].rolling(n).min().shift(1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    hh_, lo_, c = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    pc = c.shift()
    tr = pd.concat([hh_ - lo_, (hh_ - pc).abs(), (lo_ - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    hh_, lo_ = df["high"].astype(float), df["low"].astype(float)
    up, dn = hh_.diff(), -lo_.diff()
    plus = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    tr = atr(df, n).replace(0, np.nan)
    pdi = 100 * plus.ewm(alpha=1 / n, adjust=False).mean() / tr
    mdi = 100 * minus.ewm(alpha=1 / n, adjust=False).mean() / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean().fillna(0), pdi.fillna(0), mdi.fillna(0)


def resample(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    return (df.resample(f"{minutes}min", label="left", closed="left")
              .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
              .dropna())


def _map_to_m5(s: pd.Series, df5: pd.DataFrame, minutes: int) -> pd.Series:
    """Перенос значения закрытой старшей свечи на M5 без look-ahead."""
    s = s.copy()
    s.index = s.index + pd.Timedelta(minutes=minutes)
    return s.reindex(df5.index, method="ffill")


def _scores(long: object, short: object, index: pd.Index) -> tuple[pd.Series, pd.Series]:
    lo = pd.Series(np.clip(np.asarray(long, dtype=float), 0, 100), index=index).fillna(0.0)
    sh = pd.Series(np.clip(np.asarray(short, dtype=float), 0, 100), index=index).fillna(0.0)
    return lo, sh


def s1_trend(df5: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    c = df5["close"].astype(float)
    e20, e50 = ema(c, 20), ema(c, 50)
    ad, pdi, mdi = adx(df5)
    h1 = resample(df5, 60)
    h1_up = _map_to_m5((ema(h1["close"], 20) > ema(h1["close"], 50)).astype(float), df5, 60)
    streng = ((ad - 20) / 20).clip(0, 1)
    ok = ad > 20
    lo = (e20 > e50) & (pdi > mdi) & ok
    sh = (e20 < e50) & (mdi > pdi) & ok
    return _scores(np.where(lo, 65 + 20 * streng + 15 * h1_up, 0.0),
                   np.where(sh, 65 + 20 * streng + 15 * (1 - h1_up), 0.0), df5.index)


def s2_breakout(df5: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    c, hh_, lo_, v = (df5[k].astype(float) for k in ("close", "high", "low", "volume"))
    hh, ll = donchian(df5, 20)
    a = atr(df5, 14)
    a_ma = a.rolling(50).mean()
    v_ma = v.rolling(50).mean()
    h1 = resample(df5, 60)
    h1_up = _map_to_m5((h1["close"] > ema(h1["close"], 20)).astype(float), df5, 60)
    vol_ok = v > 1.2 * v_ma
    atr_ok = a > 0.9 * a_ma
    lo = (c > hh) & vol_ok & atr_ok
    sh = (c < ll) & vol_ok & atr_ok
    power = ((c - hh) / a).clip(0, 1)
    return _scores(np.where(lo, 65 + 20 * power + 15 * h1_up, 0.0),
                   np.where(sh, 65 + 20 * power + 15 * (1 - h1_up), 0.0), df5.index)


def s3_meanreversion(df5: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    c = df5["close"].astype(float)
    mid, sd = bollinger(c, 20, 2.0)
    r = rsi(c, 14)
    h1 = resample(df5, 60)
    ad1, _, _ = adx(h1)
    h1_range = _map_to_m5((ad1 < 25).astype(float), df5, 60)
    lo = (c < mid - 2 * sd) & (r < 30)
    sh = (c > mid + 2 * sd) & (r > 70)
    depth_lo = ((30 - r) / 30).clip(0, 1)
    depth_sh = ((r - 70) / 30).clip(0, 1)
    return _scores(np.where(lo, 65 + 20 * depth_lo + 15 * h1_range, 0.0),
                   np.where(sh, 65 + 20 * depth_sh + 15 * h1_range, 0.0), df5.index)


def regime(df5: pd.DataFrame) -> pd.Series:
    """TREND / BREAKOUT / RANGE / UNCERTAIN (строковые метки, только закрытые данные)."""
    h1 = resample(df5, 60)
    ad1, _, _ = adx(h1)
    e20, e50 = ema(h1["close"], 20), ema(h1["close"], 50)
    spread = ((e20 - e50).abs() / h1["close"]).reindex(df5.index, method="ffill")
    ad1m = ad1.reindex(df5.index, method="ffill")
    a = atr(df5, 14)
    pct = a.rolling(200).apply(lambda x: (x[-1] > x).mean(), raw=True).fillna(0.5)
    out = pd.Series("UNCERTAIN", index=df5.index)
    out[(ad1m < 20)] = "RANGE"
    out[(ad1m >= 20) & (pct > 0.6)] = "BREAKOUT"
    out[(ad1m > 25) & (spread > 0.001)] = "TREND"
    return out


def adaptive(df5: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    rg = regime(df5)
    l1, s1 = s1_trend(df5)
    l2, s2 = s2_breakout(df5)
    l3, s3 = s3_meanreversion(df5)
    lo = pd.Series(0.0, index=df5.index)
    sh = pd.Series(0.0, index=df5.index)
    lo[rg == "TREND"], sh[rg == "TREND"] = l1[rg == "TREND"], s1[rg == "TREND"]
    lo[rg == "BREAKOUT"], sh[rg == "BREAKOUT"] = l2[rg == "BREAKOUT"], s2[rg == "BREAKOUT"]
    lo[rg == "RANGE"], sh[rg == "RANGE"] = l3[rg == "RANGE"], s3[rg == "RANGE"]
    return lo, sh


def m15_confirm(df5: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Подтверждение добора по M15: направление EMA20/50 и ADX>18 на закрытой M15."""
    m15 = resample(df5, 15)
    e20, e50 = ema(m15["close"], 20), ema(m15["close"], 50)
    ad, pdi, mdi = adx(m15)
    lo = ((e20 > e50) & (ad > 18) & (pdi > mdi)).astype(float) * 100
    sh = ((e20 < e50) & (ad > 18) & (mdi > pdi)).astype(float) * 100
    return _map_to_m5(lo, df5, 15), _map_to_m5(sh, df5, 15)

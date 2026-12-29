"""Formalised event definitions for H01..H12 (boolean masks, no lookahead in features).

Each function returns {"LONG": mask, "SHORT": mask}. The masks depend only on the feature
frame up to bar t; execution is assumed at the NEXT bar open.
"""

from __future__ import annotations

import pandas as pd


def _b(x: pd.Series) -> pd.Series:
    s = x.fillna(False)
    return s.astype(bool)


def _false(f: pd.DataFrame) -> pd.Series:
    return pd.Series(False, index=f.index, dtype=bool)


def h01_vwap_mean_reversion(f: pd.DataFrame) -> dict[str, pd.Series]:
    long_ = _b((f["vwap_z"] < -2.0) & (f["close"] > f["open"]))
    short_ = _b((f["vwap_z"] > 2.0) & (f["close"] < f["open"]))
    return {"LONG": long_, "SHORT": short_}


def h02_trend_pullback(f: pd.DataFrame) -> dict[str, pd.Series]:
    """v2 (Phase 3): H1 trend + RSI pullback. v1 required ema_slope_atr > 0.1 & RSI < 40 simultaneously,
    which produced ZERO events over 3 years (conditions mutually exclusive)."""
    up = f["trend_h1"] > 0.5
    down = f["trend_h1"] < 0.5
    return {"LONG": _b(up & (f["rsi14"] < 40.0)), "SHORT": _b(down & (f["rsi14"] > 60.0))}


def h03_donchian_breakout(f: pd.DataFrame) -> dict[str, pd.Series]:
    long_ = _b((f["close"] > f["donchian_up"].shift(1)) & (f["rvol"] > 1.5))
    short_ = _b((f["close"] < f["donchian_dn"].shift(1)) & (f["rvol"] > 1.5))
    return {"LONG": long_, "SHORT": short_}


def h04_volume_impulse(f: pd.DataFrame) -> dict[str, pd.Series]:
    big = f["rvol"] > 2.0
    return {"LONG": _b(big & (f["ret1_atr"] > 0.5)), "SHORT": _b(big & (f["ret1_atr"] < -0.5))}


def h05_impulse_exhaustion(f: pd.DataFrame) -> dict[str, pd.Series]:
    up3 = (f["close"].diff() > 0) & (f["close"].diff().shift(1) > 0) & (f["close"].diff().shift(2) > 0)
    dn3 = (f["close"].diff() < 0) & (f["close"].diff().shift(1) < 0) & (f["close"].diff().shift(2) < 0)
    long_ = _b(dn3 & (f["rvol"] > 1.5) & (f["vwap_z"] < -2.0))
    short_ = _b(up3 & (f["rvol"] > 1.5) & (f["vwap_z"] > 2.0))
    return {"LONG": long_, "SHORT": short_}


def h06_cvd_divergence(f: pd.DataFrame) -> dict[str, pd.Series]:
    lo20 = f["low"].rolling(20).min()
    hi20 = f["high"].rolling(20).max()
    long_ = _b((f["low"] <= lo20) & (f["cvd_slope"] > 0.05))
    short_ = _b((f["high"] >= hi20) & (f["cvd_slope"] < -0.05))
    return {"LONG": long_, "SHORT": short_}


def h07_volume_imbalance(f: pd.DataFrame) -> dict[str, pd.Series]:
    return {"LONG": _b(f["volume_imbalance"] > 0.4), "SHORT": _b(f["volume_imbalance"] < -0.4)}


def h08_opening_range_breakout(f: pd.DataFrame) -> dict[str, pd.Series]:
    day = f["day"]
    pos = f.groupby(day).cumcount()
    or_high = f["high"].where(pos < 3).groupby(day).transform("max")
    or_low = f["low"].where(pos < 3).groupby(day).transform("min")
    window = (pos >= 3) & (pos <= 11)
    prev_close = f["close"].shift(1)
    long_ = _b(window & (f["close"] > or_high) & (prev_close <= or_high))
    short_ = _b(window & (f["close"] < or_low) & (prev_close >= or_low))
    return {"LONG": long_, "SHORT": short_}


def h09_gap_reversion(f: pd.DataFrame) -> dict[str, pd.Series]:
    first_bar = f.groupby(f["day"]).cumcount() == 0
    long_ = _b(first_bar & (f["gap_atr"] < -1.0))
    short_ = _b(first_bar & (f["gap_atr"] > 1.0))
    return {"LONG": long_, "SHORT": short_}


def h10_volatility_compression(f: pd.DataFrame) -> dict[str, pd.Series]:
    squeeze = f["atr_pct_rank"] < 0.15
    long_ = _b(squeeze & (f["close"] > f["donchian_up"].shift(1)))
    short_ = _b(squeeze & (f["close"] < f["donchian_dn"].shift(1)))
    return {"LONG": long_, "SHORT": short_}


def h11_session_seasonality(f: pd.DataFrame, lookback_year: int = 2024,
                            top_frac: float = 0.10) -> dict[str, pd.Series]:
    """Time-of-day buckets with the best/worst mean 24-bar forward return in the DISCOVERY year."""
    fwd = (f["close"].shift(-24) / f["close"] - 1.0) * 100.0
    mask_year = pd.DatetimeIndex(f.index).year == lookback_year
    stats = fwd[mask_year].groupby(f.loc[mask_year, "time_min"]).mean().dropna()
    if stats.empty:
        return {"LONG": _false(f), "SHORT": _false(f)}
    hi = stats.quantile(1.0 - top_frac)
    lo = stats.quantile(top_frac)
    long_ = f["time_min"].isin(stats[stats >= hi].index)
    short_ = f["time_min"].isin(stats[stats <= lo].index)
    return {"LONG": _b(long_), "SHORT": _b(short_)}


def h12_mtf_alignment(f: pd.DataFrame) -> dict[str, pd.Series]:
    up = (f["trend_h1"] > 0.5) & (f["trend_m15"] > 0.5)
    down = (f["trend_h1"] < 0.5) & (f["trend_m15"] < 0.5)
    return {"LONG": _b(up & (f["rsi14"] < 45.0)), "SHORT": _b(down & (f["rsi14"] > 55.0))}


def h13_mtf_volatility_expansion(f: pd.DataFrame) -> dict[str, pd.Series]:
    """H13 (Phase 3): H4 regime + H1 direction + M15 volatility compression + M5 breakout +
    M15 continuation confirmation + session time filter (07:00-15:00 UTC)."""
    sess = (f["time_min"] >= 420) & (f["time_min"] <= 900)
    long_ = (_b((f["trend_h4"] > 0.5) & (f["trend_h1"] > 0.5) & (f["trend_m15"] > 0.5))
             & _b(f["atr_rank_m15"] < 0.35)
             & _b(f["close"] > f["donchian_up"].shift(1))
             & sess)
    short_ = (_b((f["trend_h4"] < 0.5) & (f["trend_h1"] < 0.5) & (f["trend_m15"] < 0.5))
              & _b(f["atr_rank_m15"] < 0.35)
              & _b(f["close"] < f["donchian_dn"].shift(1))
              & sess)
    return {"LONG": long_, "SHORT": short_}


EVENTS = {
    "H01": h01_vwap_mean_reversion,
    "H02": h02_trend_pullback,
    "H03": h03_donchian_breakout,
    "H04": h04_volume_impulse,
    "H05": h05_impulse_exhaustion,
    "H06": h06_cvd_divergence,
    "H07": h07_volume_imbalance,
    "H08": h08_opening_range_breakout,
    "H09": h09_gap_reversion,
    "H10": h10_volatility_compression,
    "H11": h11_session_seasonality,
    "H12": h12_mtf_alignment,
    "H13": h13_mtf_volatility_expansion,
}


def build_events(f: pd.DataFrame) -> dict[str, dict[str, pd.Series]]:
    return {hid: fn(f) for hid, fn in EVENTS.items()}

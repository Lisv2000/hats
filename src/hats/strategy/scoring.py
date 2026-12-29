"""Signal scoring 0..100 for LONG/SHORT (STRATEGY_SPEC: weights per component, thresholds 65/75).

Components are expressed as signed strength in [-1, +1] (+ favours LONG).
Missing mandatory components block the signal; missing optional components are excluded
and the remaining weights are renormalised.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from hats.indicators import adx, atr, cvd_proxy, rsi, vwap
from hats.indicators.intermarket import basis_zscore

WEIGHTS_M5: dict[str, float] = {
    "vwap": 20.0,
    "ema_kama": 15.0,
    "cvd": 20.0,
    "rvol": 15.0,
    "adx_dmi": 5.0,
    "basis": 15.0,
    "breadth": 10.0,
}

WEIGHTS_M15: dict[str, float] = {
    "vwap": 15.0,
    "ema_kama": 25.0,
    "cvd": 10.0,
    "rvol": 10.0,
    "adx_dmi": 25.0,
    "basis": 5.0,
    "breadth": 10.0,
}

MANDATORY: tuple[str, ...] = ("vwap", "ema_kama", "cvd", "rvol", "adx_dmi")
OPTIONAL: tuple[str, ...] = ("basis", "breadth")

ENTRY_THRESHOLD = 65.0
CONFIRMATION_THRESHOLD = 75.0


def _tanh(x: pd.Series) -> pd.Series:
    return pd.Series(np.tanh(x.to_numpy(dtype=float)), index=x.index)


def component_signals(
    df: pd.DataFrame,
    *,
    basis: pd.Series | None = None,
    breadth: pd.Series | None = None,
    vwap_col: str | None = None,
) -> pd.DataFrame:
    """Build signed [-1..1] component strengths from an OHLCV frame (higher TF expected).

    `basis` and `breadth` are optional external series aligned by index.
    """
    close = df["close"].astype(float)
    a = atr(df["high"], df["low"], df["close"], 14).replace(0.0, np.nan)

    if vwap_col and vwap_col in df:
        vw = df[vwap_col].astype(float)
    else:
        session = pd.Series(pd.Index(df.index).date, index=df.index)
        vw = vwap(close, df["volume"].astype(float), session)
    vwap_s = _tanh((close - vw) / a)

    fast = close.ewm(span=9, adjust=False).mean()
    slow = close.ewm(span=50, adjust=False).mean()
    ema_s = _tanh((fast - slow) / a)

    if "volume_buy" in df and "volume_sell" in df:
        cvd = cvd_proxy(df["volume_buy"], df["volume_sell"])
    else:
        signed_vol = np.sign(close.diff().fillna(0.0)) * df["volume"].astype(float)
        cvd = signed_vol.cumsum()
    cvd_mean = cvd.rolling(60, min_periods=20).mean()
    cvd_std = cvd.rolling(60, min_periods=20).std(ddof=0).replace(0.0, np.nan)
    cvd_s = _tanh((cvd - cvd_mean) / (cvd_std * 3.0).replace(0.0, np.nan))

    vol = df["volume"].astype(float)
    rvol_avg = vol.shift(1).rolling(20, min_periods=5).mean().replace(0.0, np.nan)
    rvol_v = (vol / rvol_avg).clip(0.0, 3.0)
    direction = np.sign(close.diff().fillna(0.0))
    rvol_s = (direction * (rvol_v - 1.0).clip(0.0, 2.0) / 2.0).clip(-1.0, 1.0)

    adx_v, plus_di, minus_di = adx(df["high"], df["low"], df["close"], 14)
    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    adx_s = ((plus_di - minus_di) / di_sum * (adx_v.clip(0.0, 25.0) / 25.0)).clip(-1.0, 1.0)

    out = pd.DataFrame(
        {"vwap": vwap_s, "ema_kama": ema_s, "cvd": cvd_s, "rvol": rvol_s, "adx_dmi": adx_s},
        index=df.index,
    )
    if basis is not None:
        out["basis"] = (-_tanh(basis_zscore(basis.astype(float), 60))).reindex(df.index)
    else:
        out["basis"] = np.nan
    if breadth is not None:
        out["breadth"] = breadth.astype(float).reindex(df.index).clip(-1.0, 1.0)
    else:
        out["breadth"] = np.nan
    return out


def score_series(
    signals: pd.DataFrame, weights: Mapping[str, float], side: str, mandatory: Sequence[str] = MANDATORY
) -> pd.Series:
    """Weighted score 0..100 per bar; NaN where mandatory components are missing."""
    w = pd.Series(dict(weights), dtype=float)
    cols = [c for c in w.index if c in signals.columns]
    raw = signals[cols]
    if side.upper() == "LONG":
        mapped = (raw + 1.0) / 2.0
    elif side.upper() == "SHORT":
        mapped = (1.0 - raw) / 2.0
    else:
        raise ValueError(f"unknown side: {side}")
    avail = mapped.notna()
    ww = w.reindex(cols)
    num = (mapped.fillna(0.0) * ww).sum(axis=1)
    den = (avail * ww).sum(axis=1).replace(0.0, np.nan)
    score = num / den * 100.0
    missing_mandatory = [c for c in mandatory if c in signals.columns]
    if missing_mandatory:
        blocked = raw[missing_mandatory].isna().any(axis=1)
        score = score.where(~blocked)
    return score.round(2)


def score_row(signals: Mapping[str, float | None], weights: Mapping[str, float], side: str) -> float | None:
    """Convenience: score a single row (NaN/None in a mandatory component -> None)."""
    s = pd.DataFrame([{k: (np.nan if v is None else v) for k, v in signals.items()}])
    out = score_series(s, weights, side)
    val = out.iloc[0]
    return None if pd.isna(val) else float(val)


def rsi_component(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Extra helper: RSI mapped to [-1,1] (used by Mean Reversion strategies)."""
    r = rsi(df["close"], period)
    return ((50.0 - r) / 50.0).clip(-1.0, 1.0)

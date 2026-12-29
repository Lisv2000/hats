"""Forward returns: entry at the NEXT bar open (never the signal bar close), exit at close of bar i+h."""

from __future__ import annotations

import pandas as pd

HORIZONS: tuple[int, ...] = (1, 3, 6, 12, 24, 48)


def forward_returns(df: pd.DataFrame, horizons: tuple[int, ...] = HORIZONS) -> dict[int, pd.Series]:
    """Gross % return, LONG view: entry = open[i+1], exit = close[i+h]."""
    entry = df["open"].astype(float).shift(-1)
    close = df["close"].astype(float)
    return {h: (close.shift(-h) / entry - 1.0) * 100.0 for h in horizons}


def conditional_baseline(fwd: pd.Series, years: pd.Series | None = None) -> dict[str, float]:
    """Unconditional baseline (all bars, no event filter)."""
    out = {"all": float(fwd.mean())}
    if years is not None:
        for y in sorted(years.dropna().unique()):
            out[str(y)] = float(fwd[years == y].mean())
    return out

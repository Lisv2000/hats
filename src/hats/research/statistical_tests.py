"""Statistical helpers: t-based CI, p-values (normal approx), circular block bootstrap, BH correction."""

from __future__ import annotations

import math

import numpy as np

Z_95 = 1.959963984540054


def mean_ci(values: np.ndarray, alpha: float = 0.05) -> tuple[float, float]:
    n = len(values)
    if n < 2:
        return float("nan"), float("nan")
    m = float(values.mean())
    se = float(values.std(ddof=1) / math.sqrt(n))
    z = Z_95 if alpha == 0.05 else 1.6448536269514722  # 90% for alpha=0.10
    return m - z * se, m + z * se


def t_stat_pvalue(values: np.ndarray) -> tuple[float, float]:
    n = len(values)
    if n < 2:
        return 0.0, 1.0
    m = float(values.mean())
    sd = float(values.std(ddof=1))
    if sd == 0:
        return 0.0, 1.0
    t = m / (sd / math.sqrt(n))
    p = math.erfc(abs(t) / math.sqrt(2.0))
    return t, p


def block_bootstrap_ci(values: np.ndarray, block: int = 12, n_boot: int = 400, seed: int = 42,
                       alpha: float = 0.05) -> tuple[float, float]:
    """Circular block bootstrap CI for the mean (keeps autocorrelation of overlapping horizons)."""
    n = len(values)
    if n < 3:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    nb = max(1, n // block)
    starts = rng.integers(0, n, size=(n_boot, nb))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    sample = values[idx.reshape(n_boot, -1)].reshape(n_boot, -1).mean(axis=1)
    lo = float(np.quantile(sample, alpha / 2.0))
    hi = float(np.quantile(sample, 1.0 - alpha / 2.0))
    return lo, hi


def benjamini_hochberg(pvals: list[float] | np.ndarray) -> np.ndarray:
    p = np.asarray(pvals, dtype=float)
    n = len(p)
    if n == 0:
        return p
    order = np.argsort(p)
    ranked = p[order]
    adj = ranked * n / (np.arange(1, n + 1))
    adj = np.minimum.accumulate(adj[::-1])[::-1]
    adj = np.clip(adj, 0.0, 1.0)
    out = np.empty(n)
    out[order] = adj
    return out

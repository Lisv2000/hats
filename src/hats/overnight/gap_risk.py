"""Gap risk: historical gap statistics and stress loss (RISK_POLICY: calibrate separately
for ordinary days and weekends/holidays)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from statistics import mean, pstdev


def gap_pct(open_price: Decimal, prev_close: Decimal) -> float:
    """Overnight gap in percent (positive = gap up)."""
    if prev_close == 0:
        return 0.0
    return float((open_price / prev_close - Decimal("1")) * Decimal("100"))


def gap_stats(gaps: Sequence[float]) -> dict[str, float]:
    """Mean/std/p95/worst of historical gaps (percent values, signed)."""
    if not gaps:
        return {"n": 0.0, "mean": 0.0, "std": 0.0, "p95": 0.0, "worst": 0.0}
    ordered = sorted(gaps)
    idx = min(int(round(0.95 * (len(ordered) - 1))), len(ordered) - 1)
    return {
        "n": float(len(gaps)),
        "mean": mean(gaps),
        "std": pstdev(gaps) if len(gaps) > 1 else 0.0,
        "p95": ordered[idx],
        "worst": min(gaps),
    }


def gap_stress_loss(lots: int, price: Decimal, point_value: Decimal, gap_pct_value: float) -> Decimal:
    """Adverse gap loss in RUB for a position of `lots` (gap against the position)."""
    move = price * Decimal(str(abs(gap_pct_value))) / Decimal("100")
    return move * point_value * Decimal(lots)


def is_critical_gap(gap_pct_value: float, threshold: float = 3.0) -> bool:
    return abs(gap_pct_value) >= threshold

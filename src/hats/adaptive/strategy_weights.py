"""Strategy weights: bounded, normalised blending driven by recent performance."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from statistics import mean, pstdev


def blend_weights(
    weights: Mapping[str, float],
    pnl_by_key: Mapping[str, Sequence[Decimal]],
    *,
    learning_rate: float = 0.2,
    min_trades: int = 10,
    floor: float = 0.05,
    max_weight: float = 0.6,
) -> dict[str, float]:
    """Tilt each weight by its Sharpe-like score; keep weights flat when data is thin.

    Result is normalised to sum 1, each weight in [floor, max_weight].
    """
    if not weights:
        return {}
    raw: dict[str, float] = {}
    for key, weight in weights.items():
        pnls = list(pnl_by_key.get(key, []))
        if len(pnls) < min_trades:
            raw[key] = weight
            continue
        values = [float(p) for p in pnls]
        sd = pstdev(values)
        score = mean(values) / sd if sd > 0 else 0.0
        tilt = max(-1.0, min(1.0, score))
        raw[key] = max(weight * (1.0 + learning_rate * tilt), floor)
    total = sum(raw.values())
    if total <= 0:
        return {k: round(1.0 / len(weights), 4) for k in weights}
    normalised = {k: v / total for k, v in raw.items()}
    # water-filling cap: excess above max_weight is redistributed to the other keys
    for _ in range(len(normalised)):
        over = [k for k, v in normalised.items() if v > max_weight]
        if not over:
            break
        excess = sum(normalised[k] - max_weight for k in over)
        free = [k for k in normalised if k not in over]
        free_total = sum(normalised[k] for k in free)
        if free_total <= 0:
            break
        for k in over:
            normalised[k] = max_weight
        for k in free:
            normalised[k] += excess * normalised[k] / free_total
    return {k: round(v, 4) for k, v in normalised.items()}

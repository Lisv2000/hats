"""Overnight score (0..100) and carry decision (0 / 50% / 100% of target).

Weights (STRATEGY_SPEC): H1 20, H4 15, D1 10, ADX H1>25 10, profitability 10, CVD 10,
funding 10, no critical events 10, volatility 5.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from math import ceil

COMPONENT_WEIGHTS: dict[str, float] = {
    "h1_direction": 20.0,
    "h4_direction": 15.0,
    "d1_direction": 10.0,
    "adx_h1": 10.0,
    "profitable": 10.0,
    "cvd": 10.0,
    "funding": 10.0,
    "no_events": 10.0,
    "volatility": 5.0,
}
TOTAL_WEIGHT = sum(COMPONENT_WEIGHTS.values())
assert TOTAL_WEIGHT == 100.0


class OvernightAction(StrEnum):
    CLOSE = "CLOSE"
    HALF = "HALF"
    FULL = "FULL"


@dataclass(frozen=True)
class OvernightScoreWeights:
    partial_threshold: float = 60.0
    full_threshold: float = 80.0


@dataclass(frozen=True)
class OvernightDecision:
    score: float
    action: OvernightAction
    lots: int


def compute_overnight_score(components: Mapping[str, float]) -> float:
    """Each component is a strength in [0, 1]; the result is 0..100."""
    total = 0.0
    for name, weight in COMPONENT_WEIGHTS.items():
        value = float(components.get(name, 0.0))
        if value < 0.0:
            value = 0.0
        elif value > 1.0:
            value = 1.0
        total += value * weight
    return round(total, 2)


def decide_overnight(
    score: float,
    *,
    current_lots: int,
    target_lots: int,
    weights: OvernightScoreWeights | None = None,
) -> OvernightDecision:
    """<60 -> close, 60..79 -> leave at most 50% of target, >=80 -> keep current volume."""
    w = weights or OvernightScoreWeights()
    if score < w.partial_threshold:
        return OvernightDecision(score, OvernightAction.CLOSE, 0)
    if score < w.full_threshold:
        half_cap = min(current_lots, int(ceil(target_lots / 2)))
        return OvernightDecision(score, OvernightAction.HALF, max(half_cap, 0))
    # Overnight never increases the position size
    return OvernightDecision(score, OvernightAction.FULL, current_lots)

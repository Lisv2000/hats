"""Overnight module: score, carry decision, gap risk, funding, event risk."""

from hats.overnight.event_risk import EventRisk, EventWindow, has_critical_event
from hats.overnight.funding import funding_cost, funding_decision_ok
from hats.overnight.gap_risk import (
    gap_pct,
    gap_stats,
    gap_stress_loss,
    is_critical_gap,
)
from hats.overnight.manager import (
    OvernightAction,
    OvernightDecision,
    OvernightScoreWeights,
    compute_overnight_score,
    decide_overnight,
)

__all__ = [
    "EventRisk",
    "EventWindow",
    "OvernightAction",
    "OvernightDecision",
    "OvernightScoreWeights",
    "compute_overnight_score",
    "decide_overnight",
    "funding_cost",
    "funding_decision_ok",
    "gap_pct",
    "gap_stats",
    "gap_stress_loss",
    "has_critical_event",
    "is_critical_gap",
]

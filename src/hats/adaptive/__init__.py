"""Adaptive layer: performance monitoring, weight blending, parameter suggestions."""

from hats.adaptive.engine import AdaptiveEngine, AdaptiveReport
from hats.adaptive.parameter_optimizer import (
    OptimizationResult,
    ParamSet,
    evaluate_params,
    optimize,
)
from hats.adaptive.performance_monitor import PerformanceStats, monitor, recent_stats, summarize
from hats.adaptive.strategy_weights import blend_weights

__all__ = [
    "AdaptiveEngine",
    "AdaptiveReport",
    "OptimizationResult",
    "ParamSet",
    "PerformanceStats",
    "blend_weights",
    "evaluate_params",
    "monitor",
    "optimize",
    "recent_stats",
    "summarize",
]

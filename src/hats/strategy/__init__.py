"""Strategy layer: regime detection, scoring, four strategy triggers."""

from hats.strategy.legacy import LegacyScoreStrategy
from hats.strategy.regime import MarketRegime, detect_regime
from hats.strategy.scoring import (
    CONFIRMATION_THRESHOLD,
    ENTRY_THRESHOLD,
    MANDATORY,
    OPTIONAL,
    WEIGHTS_M5,
    WEIGHTS_M15,
    component_signals,
    rsi_component,
    score_row,
    score_series,
)
from hats.strategy.selector import (
    AddDecision,
    ScalePlan,
    evaluate_add,
    evaluate_profit_add,
    opposite_confirmation,
    plan_scaled_entry,
)
from hats.strategy.strategies import (
    StrategySignals,
    intermarket,
    mean_reversion,
    trend_following,
    volatility_breakout,
)

__all__ = [
    "CONFIRMATION_THRESHOLD",
    "ENTRY_THRESHOLD",
    "MANDATORY",
    "OPTIONAL",
    "WEIGHTS_M5",
    "WEIGHTS_M15",
    "MarketRegime",
    "AddDecision",
    "ScalePlan",
    "evaluate_add",
    "evaluate_profit_add",
    "opposite_confirmation",
    "plan_scaled_entry",
    "LegacyScoreStrategy",
    "StrategySignals",
    "component_signals",
    "detect_regime",
    "intermarket",
    "mean_reversion",
    "rsi_component",
    "score_row",
    "score_series",
    "trend_following",
    "volatility_breakout",
]

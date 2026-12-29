"""Backtesting: fill/cost model, event-driven engine over closed bars, metrics, walk-forward."""

from hats.backtesting.engine import BacktestConfig, BacktestResult, Trade, run_backtest
from hats.backtesting.fill_simulator import CostModel
from hats.backtesting.metrics import Metrics, compute_metrics
from hats.backtesting.walk_forward import (
    WalkForwardWindow,
    align_higher_tf_series,
    combine_scores,
    make_walk_forward_windows,
)

__all__ = [
    "WalkForwardWindow",
    "align_higher_tf_series",
    "combine_scores",
    "make_walk_forward_windows",
    "BacktestConfig",
    "BacktestResult",
    "CostModel",
    "Metrics",
    "Trade",
    "compute_metrics",
    "run_backtest",
]

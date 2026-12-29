"""Adaptive engine: performance monitor + weight blending + parameter suggestions.

Never applies anything to LIVE: `live_applied` is always False and parameter changes
are suggestions only (guarded by `adaptive.auto_apply_live_parameters=false`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

import pandas as pd

from hats.adaptive.parameter_optimizer import OptimizationResult, ParamSet, optimize
from hats.adaptive.performance_monitor import PerformanceStats, monitor
from hats.adaptive.strategy_weights import blend_weights
from hats.backtesting.engine import Trade
from hats.core.config import AdaptiveConfig


@dataclass(frozen=True)
class AdaptiveReport:
    stats: dict[str, PerformanceStats]
    weights: dict[str, float]
    params: ParamSet | None
    params_accepted: bool
    live_applied: bool
    reason: str


class AdaptiveEngine:
    def __init__(
        self,
        cfg: AdaptiveConfig,
        *,
        weights: Mapping[str, float] | None = None,
        params: ParamSet | None = None,
        learning_rate: float = 0.2,
    ) -> None:
        self._cfg = cfg
        self._weights = dict(weights or {})
        self._params = params or ParamSet()
        self._learning_rate = learning_rate

    def review(self, trades: Sequence[Trade], *, key_fn: Callable[[Trade], str]) -> AdaptiveReport:
        if not self._cfg.enabled:
            return AdaptiveReport({}, {}, self._params, False, False, "adaptive disabled")
        stats = monitor(trades, key_fn)
        groups: dict[str, list[Decimal]] = {}
        for t in trades:
            groups.setdefault(key_fn(t), []).append(t.pnl)
        weights = blend_weights(self._weights, groups, learning_rate=self._learning_rate) if self._weights else {}
        return AdaptiveReport(stats=stats, weights=weights, params=self._params, params_accepted=False,
                              live_applied=False, reason="review only; live apply disabled")

    def suggest_params(
        self,
        df: pd.DataFrame,
        long_score: pd.Series,
        short_score: pd.Series,
        atr_series: pd.Series,
        grid: Sequence[ParamSet],
        *,
        min_trades: int = 15,
        min_improvement_pct: float = 10.0,
    ) -> OptimizationResult:
        if not self._cfg.enabled:
            return OptimizationResult(None, Decimal("0"), None, [], False, "adaptive disabled")
        result = optimize(df, long_score, short_score, atr_series, grid, current=self._params,
                          min_trades=min_trades, min_improvement_pct=min_improvement_pct)
        if result.accepted and self._cfg.auto_apply_live_parameters:
            # deliberately unreachable in PAPER; kept explicit for the LIVE-gate audit
            self._params = result.best or self._params
        return result

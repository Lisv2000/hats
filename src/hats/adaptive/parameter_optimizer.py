"""Parameter optimizer: grid search on a training slice with acceptance guardrails.

The result is a SUGGESTION: auto-application to LIVE is disabled by design
(`adaptive.auto_apply_live_parameters` is false and LIVE itself is gated).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pandas as pd

from hats.backtesting import BacktestConfig, compute_metrics, run_backtest


@dataclass(frozen=True)
class ParamSet:
    entry_score: float = 65.0
    stop_atr: float = 1.5
    trail_atr: float = 2.0


@dataclass(frozen=True)
class OptimizationResult:
    best: ParamSet | None
    best_net: Decimal
    current_net: Decimal | None
    rows: list[dict[str, Any]]
    accepted: bool
    reason: str


def evaluate_params(
    df: pd.DataFrame,
    long_score: pd.Series,
    short_score: pd.Series,
    atr_series: pd.Series,
    params: ParamSet,
    *,
    starting_equity: Decimal = Decimal("400000"),
) -> tuple[int, Decimal]:
    cfg = BacktestConfig(entry_score=params.entry_score, stop_atr=params.stop_atr,
                         trail_atr=params.trail_atr, starting_equity=starting_equity)
    res = run_backtest(df, long_score, short_score, atr_series, cfg)
    metrics = compute_metrics(res.trades, starting_equity)
    return metrics.n_trades, metrics.net_pnl


def optimize(
    df: pd.DataFrame,
    long_score: pd.Series,
    short_score: pd.Series,
    atr_series: pd.Series,
    grid: Sequence[ParamSet],
    *,
    current: ParamSet | None = None,
    min_trades: int = 15,
    min_improvement_pct: float = 10.0,
    starting_equity: Decimal = Decimal("400000"),
) -> OptimizationResult:
    rows: list[dict[str, Any]] = []
    best: ParamSet | None = None
    best_net = Decimal("-1")
    for p in grid:
        n, net = evaluate_params(df, long_score, short_score, atr_series, p, starting_equity=starting_equity)
        rows.append({"entry": p.entry_score, "stop": p.stop_atr, "trail": p.trail_atr, "n": n, "net": str(net)})
        if n >= min_trades and (best is None or net > best_net):
            best, best_net = p, net
    if best is None:
        return OptimizationResult(None, Decimal("0"), None, rows, False, "no config reached min_trades")
    if current is None:
        return OptimizationResult(best, best_net, None, rows, False, "suggestion only (no baseline)")
    _, current_net = evaluate_params(df, long_score, short_score, atr_series, current,
                                      starting_equity=starting_equity)
    if current_net <= 0:
        improvement_ok = best_net > 0
        improvement_txt = "n/a (current <= 0)" if not improvement_ok else "positive vs non-positive"
    else:
        improvement = float((best_net - current_net) / current_net * Decimal("100"))
        improvement_ok = improvement >= min_improvement_pct
        improvement_txt = f"{improvement:.1f}%"
    accepted = best_net > current_net and improvement_ok
    reason = f"best {best_net} vs current {current_net} ({improvement_txt})"
    return OptimizationResult(best, best_net, current_net, rows, accepted, reason)

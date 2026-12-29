"""Performance monitor: per-key statistics of closed trades."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import mean, pstdev

from hats.backtesting.engine import Trade


@dataclass(frozen=True)
class PerformanceStats:
    key: str
    n: int
    win_rate: float
    net_pnl: Decimal
    profit_factor: float
    expectancy: Decimal
    max_drawdown: Decimal
    sharpe: float


def summarize(pnls: Sequence[Decimal], key: str) -> PerformanceStats:
    n = len(pnls)
    if n == 0:
        return PerformanceStats(key, 0, 0.0, Decimal("0"), 0.0, Decimal("0"), Decimal("0"), 0.0)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_profit = sum(wins, Decimal("0"))
    gross_loss = sum(losses, Decimal("0"))
    net = gross_profit + gross_loss
    pf = float(gross_profit / abs(gross_loss)) if gross_loss != 0 else 0.0
    equity = Decimal("0")
    peak = Decimal("0")
    max_dd = Decimal("0")
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    values = [float(p) for p in pnls]
    sd = pstdev(values) if n > 1 else 0.0
    sharpe = mean(values) / sd * (n ** 0.5) if sd > 0 else 0.0
    return PerformanceStats(key=key, n=n, win_rate=round(100.0 * len(wins) / n, 2), net_pnl=net,
                            profit_factor=round(pf, 3), expectancy=round(net / n, 2),
                            max_drawdown=max_dd, sharpe=round(sharpe, 2))


def monitor(trades: Iterable[Trade], key_fn: Callable[[Trade], str]) -> dict[str, PerformanceStats]:
    groups: dict[str, list[Decimal]] = {}
    for t in trades:
        groups.setdefault(key_fn(t), []).append(t.pnl)
    return {k: summarize(v, k) for k, v in groups.items()}


def recent_stats(pnls: Sequence[Decimal], window: int = 50) -> PerformanceStats:
    """Stats over the last `window` trades (rolling performance)."""
    return summarize(list(pnls)[-window:], f"last_{window}")

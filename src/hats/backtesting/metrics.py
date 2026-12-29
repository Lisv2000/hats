"""Backtest metrics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from hats.backtesting.engine import Trade


@dataclass(frozen=True)
class Metrics:
    n_trades: int
    win_rate: float
    net_pnl: Decimal
    gross_profit: Decimal
    gross_loss: Decimal
    profit_factor: float
    max_drawdown: Decimal
    avg_win: Decimal
    avg_loss: Decimal
    expectancy: Decimal
    final_equity: Decimal
    total_return_pct: float


def compute_metrics(trades: Sequence[Trade], starting_equity: Decimal) -> Metrics:
    n = len(trades)
    if n == 0:
        return Metrics(0, 0.0, Decimal("0"), Decimal("0"), Decimal("0"), 0.0, Decimal("0"), Decimal("0"),
                       Decimal("0"), Decimal("0"), starting_equity, 0.0)
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_profit = sum((t.pnl for t in wins), Decimal("0"))
    gross_loss = sum((t.pnl for t in losses), Decimal("0"))
    net = gross_profit + gross_loss
    pf = float(gross_profit / abs(gross_loss)) if gross_loss != 0 else float("inf")
    peak = starting_equity
    eq = starting_equity
    max_dd = Decimal("0")
    for t in trades:
        eq += t.pnl
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
    return Metrics(
        n_trades=n,
        win_rate=round(100.0 * len(wins) / n, 2),
        net_pnl=net,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        profit_factor=round(pf, 3) if pf != float("inf") else 0.0,
        max_drawdown=max_dd,
        avg_win=round(gross_profit / len(wins), 2) if wins else Decimal("0"),
        avg_loss=round(gross_loss / len(losses), 2) if losses else Decimal("0"),
        expectancy=round(net / n, 2),
        final_equity=starting_equity + net,
        total_return_pct=round(float(net / starting_equity * 100), 3) if starting_equity else 0.0,
    )

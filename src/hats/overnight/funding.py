"""Funding costs for carrying positions overnight."""

from __future__ import annotations

from decimal import Decimal


def funding_cost(swap_rate_per_contract: Decimal, lots: int, days: int = 1) -> Decimal:
    """Funding paid/received in RUB: swap_rate * lots * days (positive = cost)."""
    return swap_rate_per_contract * Decimal(lots) * Decimal(days)


def funding_decision_ok(cost_rub: Decimal, risk_budget_rub: Decimal, max_share: float = 0.1) -> bool:
    """Reject carry when the funding cost exceeds `max_share` of the risk budget."""
    if risk_budget_rub <= 0:
        return cost_rub <= 0
    return float(cost_rub / risk_budget_rub) <= max_share

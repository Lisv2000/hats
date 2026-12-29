"""Position sizing (RISK_POLICY):

RiskBudget = Equity * RiskPercent
LossPerContract = StopDistance * PointValue + Costs
TargetQuantity = floor(RiskBudget / LossPerContract)

Additionally capped by margin (ГО with a buffer), liquidity and max quantity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class SizingResult:
    quantity: int
    risk_budget: Decimal
    loss_per_contract: Decimal
    raw_quantity: int
    capped_by: str | None = None


def calculate_position_size(
    *,
    equity: Decimal,
    risk_pct: float,
    stop_distance: Decimal,
    point_value: Decimal,
    costs_per_contract: Decimal = Decimal("0"),
    free_margin: Decimal | None = None,
    go_per_contract: Decimal | None = None,
    margin_buffer: float = 1.25,
    liquidity_max: int | None = None,
    max_quantity: int | None = None,
) -> SizingResult:
    if equity <= 0:
        return SizingResult(0, Decimal("0"), Decimal("0"), 0, "equity")
    if risk_pct <= 0:
        return SizingResult(0, Decimal("0"), Decimal("0"), 0, "risk_pct")
    if stop_distance <= 0 or point_value <= 0:
        return SizingResult(0, equity * Decimal(str(risk_pct)) / Decimal("100"), Decimal("0"), 0, "invalid_inputs")

    risk_budget = equity * Decimal(str(risk_pct)) / Decimal("100")
    loss_per_contract = stop_distance * point_value + costs_per_contract
    if loss_per_contract <= 0:
        return SizingResult(0, risk_budget, loss_per_contract, 0, "loss_per_contract")
    raw = int(risk_budget // loss_per_contract)

    qty = raw
    capped_by: str | None = None

    if free_margin is not None and go_per_contract is not None and go_per_contract > 0:
        margin_qty = int(free_margin // (go_per_contract * Decimal(str(margin_buffer))))
        if margin_qty < qty:
            qty, capped_by = margin_qty, "margin"
    if liquidity_max is not None and liquidity_max < qty:
        qty, capped_by = liquidity_max, "liquidity"
    if max_quantity is not None and max_quantity < qty:
        qty, capped_by = max_quantity, "max_quantity"

    qty = max(qty, 0)
    return SizingResult(qty, risk_budget, loss_per_contract, raw, capped_by)


def risk_amount(quantity: int, stop_distance: Decimal, point_value: Decimal, costs_per_contract: Decimal = Decimal("0")) -> Decimal:
    """Cash risk of a position (price risk + costs) in RUB."""
    return Decimal(quantity) * (stop_distance * point_value + costs_per_contract)


def risk_pct_of_equity(quantity: int, stop_distance: Decimal, point_value: Decimal, equity: Decimal,
                        costs_per_contract: Decimal = Decimal("0")) -> float:
    if equity <= 0:
        return math.inf
    return float(risk_amount(quantity, stop_distance, point_value, costs_per_contract) / equity * Decimal("100"))

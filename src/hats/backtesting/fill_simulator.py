"""Execution cost model for backtests: commission + adverse slippage in ticks."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CostModel:
    commission_rate: Decimal = Decimal("0.00025")  # per side (T-Invest all-in)
    slippage_ticks: int = 1
    tick_size: Decimal = Decimal("0.5")

    def fill_price(self, price: Decimal, side: str, *, is_entry: bool) -> Decimal:
        """Adverse slippage: BUY pays more, SELL receives less."""
        slip = self.tick_size * self.slippage_ticks
        if side.upper() == "BUY":
            return price + slip
        if side.upper() == "SELL":
            return price - slip
        raise ValueError(f"unknown side: {side}")

    def commission(self, price: Decimal, quantity: int, point_value: Decimal) -> Decimal:
        notional = price * point_value * Decimal(quantity)
        return (notional * self.commission_rate).quantize(Decimal("0.01"))

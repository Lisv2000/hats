"""Protective stop management: initial stop, extreme tracking, ATR trailing (no widening)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class StopState:
    side: str  # "LONG" | "SHORT"
    entry_price: Decimal
    stop_price: Decimal
    atr_at_entry: Decimal
    extreme_price: Decimal

    def __post_init__(self) -> None:
        if self.side not in ("LONG", "SHORT"):
            raise ValueError(f"unknown side: {self.side}")


def initial_stop(*, side: str, entry_price: Decimal, atr: Decimal, atr_mult: float = 1.5) -> StopState:
    distance = atr * Decimal(str(atr_mult))
    stop = entry_price - distance if side == "LONG" else entry_price + distance
    return StopState(side=side, entry_price=entry_price, stop_price=stop, atr_at_entry=atr,
                     extreme_price=entry_price)


def stop_distance(state: StopState) -> Decimal:
    return abs(state.entry_price - state.stop_price)


def breakeven_stop(
    *,
    side: str,
    avg_entry: Decimal,
    commission_rate: Decimal = Decimal("0.00025"),
) -> Decimal:
    """Stop price at which the round trip (both commissions) is flat.

    LONG: avg * (1 + 2r); SHORT: avg * (1 - 2r).
    """
    if side == "LONG":
        return avg_entry * (Decimal("1") + commission_rate * 2)
    if side == "SHORT":
        return avg_entry * (Decimal("1") - commission_rate * 2)
    raise ValueError(f"unknown side: {side}")


def update_extreme(state: StopState, price: Decimal) -> StopState:
    extreme = max(state.extreme_price, price) if state.side == "LONG" else min(state.extreme_price, price)
    return StopState(state.side, state.entry_price, state.stop_price, state.atr_at_entry, extreme)


def trailing_stop(state: StopState, price: Decimal, atr: Decimal, atr_mult: float = 2.0) -> StopState:
    """Tighten the stop by atr_mult*atr from the latest price; never widen it."""
    state = update_extreme(state, price)
    band = atr * Decimal(str(atr_mult))
    if state.side == "LONG":
        candidate = max(state.extreme_price, price) - band
        new_stop = max(state.stop_price, candidate)
    else:
        candidate = min(state.extreme_price, price) + band
        new_stop = min(state.stop_price, candidate)
    return StopState(state.side, state.entry_price, new_stop, state.atr_at_entry, state.extreme_price)


def risk_per_contract(state: StopState, point_value: Decimal) -> Decimal:
    return stop_distance(state) * point_value

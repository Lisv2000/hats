"""Order lifecycle state machine (Phase 6A.3).

The order state is tracked separately from the position: a position changes only when a *fill* is applied
to PortfolioLedger, never on an acknowledgement. Transitions are validated, duplicate fills are ignored
by fill_id, and out-of-order messages are resolved by the explicit transition table.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class OrderState(StrEnum):
    CREATED = "CREATED"
    SUBMITTING = "SUBMITTING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


TERMINAL_STATES = frozenset({OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED})

ALLOWED: dict[OrderState, frozenset[OrderState]] = {
    OrderState.CREATED: frozenset({OrderState.SUBMITTING}),
    OrderState.SUBMITTING: frozenset({OrderState.ACKNOWLEDGED, OrderState.REJECTED, OrderState.UNKNOWN,
                                      OrderState.PARTIALLY_FILLED, OrderState.FILLED}),
    OrderState.ACKNOWLEDGED: frozenset({OrderState.PARTIALLY_FILLED, OrderState.FILLED,
                                        OrderState.CANCEL_PENDING, OrderState.CANCELLED, OrderState.REJECTED,
                                        OrderState.UNKNOWN}),
    OrderState.PARTIALLY_FILLED: frozenset({OrderState.PARTIALLY_FILLED, OrderState.FILLED,
                                            OrderState.CANCEL_PENDING, OrderState.CANCELLED, OrderState.UNKNOWN}),
    OrderState.CANCEL_PENDING: frozenset({OrderState.CANCELLED, OrderState.FILLED, OrderState.PARTIALLY_FILLED,
                                          OrderState.UNKNOWN}),
    OrderState.UNKNOWN: frozenset({OrderState.ACKNOWLEDGED, OrderState.REJECTED, OrderState.FILLED,
                                   OrderState.PARTIALLY_FILLED, OrderState.CANCELLED, OrderState.CANCEL_PENDING}),
    OrderState.FILLED: frozenset(),
    OrderState.CANCELLED: frozenset(),
    OrderState.REJECTED: frozenset(),
}


class OrderStateError(RuntimeError):
    """Illegal order state transition or an inconsistent broker message."""


@dataclass
class OrderTracker:
    """Mutable order record with a validated lifecycle and idempotent fill accounting."""

    client_order_id: str
    purpose: str  # ENTRY | ADD | EXIT | PROTECTIVE
    side: str  # LONG | SHORT (position direction; orders sell to exit a LONG)
    qty: int
    created_at: datetime
    state: OrderState = OrderState.CREATED
    broker_order_id: str = ""
    filled_qty: int = 0
    price: Decimal | None = None
    stop_price: Decimal | None = None
    reason: str = ""
    created_ts: str = ""
    submitted_at: str = ""
    ack_at: str = ""
    last_fill_at: str = ""
    processed_fills: dict[str, str] = field(default_factory=dict)
    anomalies: list[str] = field(default_factory=list)
    unknown_misses: int = 0

    # ------------------------------------------------------------ transitions
    def _set(self, new: OrderState) -> OrderState:
        if new is self.state:
            return self.state
        if new not in ALLOWED[self.state]:
            raise OrderStateError(f"{self.client_order_id}: illegal transition {self.state} -> {new}")
        self.state = new
        return self.state

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def remaining(self) -> int:
        return max(self.qty - self.filled_qty, 0)

    def mark_submitting(self, ts: datetime) -> OrderState:
        self.submitted_at = ts.isoformat()
        return self._set(OrderState.SUBMITTING)

    def mark_unknown(self) -> OrderState:
        if self.state in TERMINAL_STATES:
            return self.state
        if OrderState.UNKNOWN in ALLOWED[self.state]:
            return self._set(OrderState.UNKNOWN)
        return self.state

    def on_ack(self, broker_order_id: str, ts: datetime) -> OrderState:
        """Broker acknowledgement: NOT a fill (position does not change here)."""
        if not broker_order_id:
            raise OrderStateError("ack requires a broker_order_id")
        if self.broker_order_id and self.broker_order_id != broker_order_id:
            raise OrderStateError(f"{self.client_order_id}: broker_order_id mismatch "
                                  f"{self.broker_order_id} != {broker_order_id}")
        if self.state in TERMINAL_STATES:
            return self.state
        self.broker_order_id = broker_order_id
        if not self.ack_at:
            self.ack_at = ts.isoformat()
        if self.state is OrderState.PARTIALLY_FILLED:
            return self.state  # a late ack never downgrades a fill
        return self._set(OrderState.ACKNOWLEDGED)

    def on_fill(self, fill_id: str, qty: int, ts: datetime) -> bool:
        """Register a fill event. Returns False for a duplicate / already-processed fill_id."""
        if qty <= 0:
            raise OrderStateError("fill qty must be positive")
        if fill_id in self.processed_fills:
            return False
        if self.state in TERMINAL_STATES:
            self.anomalies.append(f"fill {fill_id} qty={qty} arrived in terminal state {self.state}")
            return False
        if self.filled_qty + qty > self.qty:
            raise OrderStateError(f"{self.client_order_id}: overfill {self.filled_qty}+{qty}>{self.qty}")
        self.processed_fills[fill_id] = ts.isoformat()
        self.filled_qty += qty
        self.last_fill_at = ts.isoformat()
        self._set(OrderState.FILLED if self.filled_qty >= self.qty else OrderState.PARTIALLY_FILLED)
        return True

    def request_cancel(self) -> OrderState:
        if self.state in TERMINAL_STATES:
            return self.state
        return self._set(OrderState.CANCEL_PENDING)

    def revert_cancel(self, reason: str = "cancel_refused") -> OrderState:
        """The venue refused the cancel request: return to the state implied by the fills."""
        if self.state is not OrderState.CANCEL_PENDING:
            return self.state
        self.anomalies.append(reason)
        self.state = OrderState.PARTIALLY_FILLED if self.filled_qty > 0 else OrderState.ACKNOWLEDGED
        return self.state

    def on_cancel_ack(self, ts: datetime) -> OrderState:
        if self.state in (OrderState.CANCELLED, OrderState.FILLED):
            return self.state
        if self.state is OrderState.CANCEL_PENDING:
            self.reason = self.reason or "cancelled"
            return self._set(OrderState.CANCELLED)
        # a cancel confirmation for an order we did not know was pending is still a cancel
        if self.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED, OrderState.UNKNOWN,
                          OrderState.SUBMITTING, OrderState.CREATED):
            self.request_cancel()
            self.reason = self.reason or "cancelled"
            return self._set(OrderState.CANCELLED)
        return self.state

    def on_reject(self, reason: str = "rejected") -> OrderState:
        if self.state in TERMINAL_STATES:
            return self.state
        self.reason = reason
        return self._set(OrderState.REJECTED)

    def on_expire(self) -> OrderState:
        if self.state in TERMINAL_STATES:
            return self.state
        self.reason = "expired"
        return self._set(OrderState.CANCELLED)

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict[str, object]:
        return {"client_order_id": self.client_order_id, "purpose": self.purpose, "side": self.side,
                "qty": self.qty, "created_at": self.created_ts or self.created_at.isoformat(),
                "state": self.state.value, "broker_order_id": self.broker_order_id,
                "filled_qty": self.filled_qty, "price": None if self.price is None else str(self.price),
                "stop_price": None if self.stop_price is None else str(self.stop_price),
                "reason": self.reason, "submitted_at": self.submitted_at, "ack_at": self.ack_at,
                "last_fill_at": self.last_fill_at, "processed_fills": dict(self.processed_fills),
                "anomalies": list(self.anomalies), "unknown_misses": self.unknown_misses}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> OrderTracker:
        raw_fills = data.get("processed_fills", {})
        fills: dict[str, str] = {str(k): str(v) for k, v in raw_fills.items()} if isinstance(raw_fills, Mapping) else {}
        raw_price = data.get("price")
        raw_stop = data.get("stop_price")
        tracker = cls(client_order_id=str(data["client_order_id"]), purpose=str(data.get("purpose", "ENTRY")),
                      side=str(data.get("side", "")), qty=int(str(data["qty"])),
                      created_at=datetime.fromisoformat(str(data["created_at"])),
                      state=OrderState(str(data.get("state", OrderState.CREATED.value))),
                      broker_order_id=str(data.get("broker_order_id", "")),
                      filled_qty=int(str(data.get("filled_qty", 0))),
                      price=None if raw_price is None else Decimal(str(raw_price)),
                      stop_price=None if raw_stop is None else Decimal(str(raw_stop)),
                      reason=str(data.get("reason", "")),
                      created_ts=str(data.get("created_at", "")),
                      submitted_at=str(data.get("submitted_at", "")),
                      ack_at=str(data.get("ack_at", "")),
                      last_fill_at=str(data.get("last_fill_at", "")), processed_fills=fills)
        raw_anom = data.get("anomalies", [])
        if isinstance(raw_anom, list):
            tracker.anomalies = [str(x) for x in raw_anom]
        tracker.unknown_misses = int(str(data.get("unknown_misses", 0)))
        return tracker

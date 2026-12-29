"""Live execution adapter (Phase 6A.3): idempotent order submission, sync and cancellation.

Safety rules:
- LIVE_SHADOW never sends orders (decisions only);
- SANDBOX sends orders to the broker test venue; LIVE additionally requires the
  fail-closed gate (env HATS_LIVE_CONFIRM=YES) and stays blocked in this phase;
- an UNKNOWN submission result is never retried blindly: the adapter resolves the order
  state at the broker (sync by client_order_id) before any new action;
- fills are idempotent by broker fill_id: OrderTracker.on_fill() rejects duplicates.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from hats.broker.base import (
    Broker,
    BrokerUnavailableError,
    LiveTradingDisabled,
    OrderRejectedError,
)
from hats.core.models import Fill, Order, OrderRequest, OrderStatus, OrderType, Side
from hats.core.trading_core import Action, FillEvent
from hats.execution.order_state import OrderState, OrderStateError, OrderTracker
from hats.storage.store import StateStore


class ExecutionMode(StrEnum):
    LIVE_SHADOW = "LIVE_SHADOW"
    SANDBOX = "SANDBOX"
    LIVE = "LIVE"


def parse_mode(value: str) -> ExecutionMode:
    """Fail-closed mode parsing: an unknown value is an error, not a default."""
    try:
        return ExecutionMode(value.strip().upper())
    except ValueError as exc:
        raise ValueError(f"unknown execution mode: {value!r}") from exc


def live_gate_open(env: Mapping[str, str] | None = None) -> bool:
    """Fail-closed LIVE gate: requires an explicit confirmation in the environment."""
    source = os.environ if env is None else env
    return source.get("HATS_LIVE_CONFIRM", "") == "YES"


@dataclass
class ExecutionResult:
    tracker: OrderTracker
    new_fills: list[FillEvent] = field(default_factory=list)
    error: str = ""


_ACTION_BY_PURPOSE = {"ENTRY": Action.ENTER, "ADD": Action.ADD, "EXIT": Action.EXIT, "PROTECTIVE": Action.EXIT}


class LiveExecutionAdapter:
    """Translates core decisions into broker orders and broker fills back into FillEvents."""

    def __init__(self, broker: Broker, store: StateStore | None, *, mode: ExecutionMode, symbol: str,
                 env: Mapping[str, str] | None = None) -> None:
        self._broker = broker
        self._store = store
        self._mode = mode
        self._symbol = symbol
        self._gate = live_gate_open(env)

    @property
    def mode(self) -> ExecutionMode:
        return self._mode

    @property
    def can_send_orders(self) -> bool:
        if self._mode is ExecutionMode.SANDBOX:
            return True
        return self._mode is ExecutionMode.LIVE and self._gate

    # ------------------------------------------------------------ broker reads
    def _broker_fills(self, order_id: str) -> list[Fill]:
        if self._store is None or not order_id:
            return []
        return list(self._store.fills_for_order(order_id))

    async def _find_order(self, tracker: OrderTracker) -> Order | None:
        orders = await self._broker.get_orders()
        for o in orders:
            if tracker.broker_order_id and o.order_id == tracker.broker_order_id:
                return o
            if o.client_order_id == tracker.client_order_id:
                return o
        return None

    def _collect_new_fills(self, tracker: OrderTracker) -> list[FillEvent]:
        action = _ACTION_BY_PURPOSE.get(tracker.purpose, Action.EXIT)
        out: list[FillEvent] = []
        for f in self._broker_fills(tracker.broker_order_id):
            fid = str(f.fill_id)
            if fid in tracker.processed_fills:
                continue
            qty = int(f.quantity)
            if tracker.filled_qty + qty > tracker.qty:
                tracker.anomalies.append(f"overfill ignored: fill {fid} qty={qty}")
                continue
            if not tracker.on_fill(fid, qty, f.ts):
                continue
            out.append(FillEvent(f.ts, tracker.side, action, qty, f.price, f.commission, "FULL", fid))
        return out

    def _sync_from_order(self, tracker: OrderTracker, order: Order, ts: datetime) -> list[FillEvent]:
        if order.order_id and not tracker.broker_order_id or order.order_id and tracker.state is OrderState.UNKNOWN:
            tracker.on_ack(order.order_id, ts)
        fills = self._collect_new_fills(tracker)
        if order.status is OrderStatus.REJECTED:
            tracker.on_reject("broker rejected")
        elif order.status is OrderStatus.CANCELED and not tracker.is_terminal:
            tracker.on_cancel_ack(ts)
        elif order.status is OrderStatus.FILLED and not tracker.is_terminal:
            # the fills are authoritative; if the fill log is missing, flag an anomaly (do not invent a fill)
            if tracker.filled_qty < tracker.qty:
                tracker.anomalies.append("broker reports FILLED but fills are missing in the local log")
        elif (order.status is OrderStatus.PARTIALLY_FILLED and tracker.state is OrderState.ACKNOWLEDGED
              and tracker.filled_qty == 0):
            tracker.anomalies.append("broker reports PARTIALLY_FILLED without a local fill record")
        return fills

    # ------------------------------------------------------------ submit
    async def submit(self, tracker: OrderTracker, *, side: Side, order_type: OrderType,
                     price: Decimal | None, ts: datetime) -> ExecutionResult:
        if self._mode is ExecutionMode.LIVE_SHADOW:
            raise LiveTradingDisabled("LIVE_SHADOW: order submission is disabled")
        if not self.can_send_orders:
            raise LiveTradingDisabled(f"{self._mode.value}: order submission is not authorised")
        tracker.mark_submitting(ts)
        request = OrderRequest(client_order_id=tracker.client_order_id, symbol=self._symbol,
                               side=side, order_type=order_type, quantity=tracker.qty, price=price)
        try:
            order = await self._broker.place_order(request)
        except BrokerUnavailableError as exc:
            # uncertain result: the order may exist. Never resubmit - resolve via sync().
            tracker.mark_unknown()
            return ExecutionResult(tracker, [], f"submit_unknown: {exc}")
        except OrderRejectedError as exc:
            tracker.on_reject(str(exc))
            return ExecutionResult(tracker, [], f"rejected: {exc}")
        except Exception as exc:  # noqa: BLE001 - unknown transport state is fail-closed
            tracker.mark_unknown()
            return ExecutionResult(tracker, [], f"submit_unknown: {exc!r}")
        if order.status is OrderStatus.REJECTED:
            tracker.on_reject("broker rejected")
            return ExecutionResult(tracker, [], "rejected")
        tracker.on_ack(order.order_id, ts)
        fills = self._sync_from_order(tracker, order, ts)
        return ExecutionResult(tracker, fills)

    # ------------------------------------------------------------ sync / cancel
    async def sync(self, tracker: OrderTracker, ts: datetime) -> ExecutionResult:
        try:
            order = await self._find_order(tracker)
        except BrokerUnavailableError as exc:
            return ExecutionResult(tracker, [], f"sync_unavailable: {exc}")
        if order is None:
            if tracker.state is OrderState.UNKNOWN:
                # never resubmit; resolve only after repeated successful broker order-list round-trips
                tracker.unknown_misses += 1
                if tracker.unknown_misses >= 2:
                    tracker.on_reject("not_found_at_broker")
                    return ExecutionResult(tracker, [], "resolved_unknown: not found at broker")
                return ExecutionResult(tracker, [], "still_unknown: order not found at broker")
            if tracker.state is OrderState.CANCEL_PENDING:
                tracker.on_cancel_ack(ts)
            return ExecutionResult(tracker, [], "order_not_found")
        fills = self._sync_from_order(tracker, order, ts)
        return ExecutionResult(tracker, fills)

    async def cancel(self, tracker: OrderTracker, ts: datetime) -> ExecutionResult:
        if not self.can_send_orders:
            raise LiveTradingDisabled("cancellation is not authorised in this mode")
        if tracker.is_terminal:
            return ExecutionResult(tracker, [], "already_terminal")
        tracker.request_cancel()
        if not tracker.broker_order_id:
            # never acknowledged: resolve via sync instead of guessing
            return ExecutionResult(tracker, [], "cancel_without_broker_id")
        try:
            accepted = await self._broker.cancel_order(tracker.broker_order_id)
            if not accepted:
                tracker.revert_cancel("cancel_refused_by_broker")
                return ExecutionResult(tracker, [], "cancel_refused")
        except BrokerUnavailableError as exc:
            tracker.mark_unknown()
            return ExecutionResult(tracker, [], f"cancel_unknown: {exc}")
        except Exception as exc:  # noqa: BLE001
            tracker.mark_unknown()
            return ExecutionResult(tracker, [], f"cancel_unknown: {exc!r}")
        return await self.sync(tracker, ts)

    # ------------------------------------------------------------ account / GO
    async def account_state(self) -> tuple[Decimal | None, Decimal | None]:
        """(equity, free_margin) from the venue; None when the broker cannot provide it."""
        try:
            positions = await self._broker.get_positions()
        except BrokerUnavailableError:
            return None, None
        realized = sum((p.realized_pnl for p in positions), Decimal("0"))
        return realized, None


def ensure_known_go(go: Decimal | None) -> bool:
    """Fail-closed: margin must be known and positive before any risk increase."""
    return go is not None and go > 0


__all__ = ["ExecutionMode", "ExecutionResult", "LiveExecutionAdapter", "OrderStateError", "ensure_known_go",
           "live_gate_open", "parse_mode"]

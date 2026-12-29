"""Reconciliation: compare local state with broker facts (positions, orders)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from hats.core.models import Order, Position


@dataclass(frozen=True)
class Discrepancy:
    kind: str
    detail: str
    symbol: str | None = None


def reconcile_positions(local: Mapping[str, Decimal], broker_positions: Sequence[Position]) -> list[Discrepancy]:
    """Compare local symbol->quantity map with broker positions (exact match required)."""
    broker = {p.symbol: p.quantity for p in broker_positions if p.quantity != 0}
    local_clean = {k: v for k, v in local.items() if v != 0}
    out: list[Discrepancy] = []
    for sym in sorted(set(broker) | set(local_clean)):
        lq = local_clean.get(sym, Decimal("0"))
        bq = broker.get(sym, Decimal("0"))
        if lq != bq:
            out.append(Discrepancy("position_mismatch", f"{sym}: local={lq} broker={bq}", sym))
    return out


def reconcile_orders(local_open_ids: set[str], broker_orders: Sequence[Order]) -> list[Discrepancy]:
    """Compare the set of locally tracked open order ids with broker open orders."""
    broker_ids = {o.order_id for o in broker_orders}
    out: list[Discrepancy] = []
    for oid in sorted(broker_ids - local_open_ids):
        out.append(Discrepancy("unknown_order", f"broker order {oid} is not tracked locally"))
    for oid in sorted(local_open_ids - broker_ids):
        out.append(Discrepancy("missing_order", f"local order {oid} is not present at broker"))
    return out


def is_reconciled(discrepancies: Sequence[Discrepancy]) -> bool:
    return len(discrepancies) == 0

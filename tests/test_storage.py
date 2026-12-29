from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from hats.core.clock import FakeClock
from hats.core.models import Fill, Order, OrderStatus, OrderType, Position, Side
from hats.storage.store import StateStore


def _order(order_id: str = "o-1") -> Order:
    t = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    return Order(
        order_id=order_id,
        client_order_id="c-1",
        symbol="IMOEXF",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        quantity=2,
        price=Decimal("2168.5"),
        status=OrderStatus.NEW,
        created_at=t,
        updated_at=t,
    )


def test_wal_and_schema(store: StateStore, tmp_path: Path) -> None:
    assert store.journal_mode() == "wal"
    assert store.schema_version() == 1
    store2 = StateStore(tmp_path / "state.sqlite")
    assert store2.schema_version() == 1
    store2.close()


def test_order_roundtrip(store: StateStore) -> None:
    o = _order()
    store.upsert_order(o)
    got = store.get_order("o-1")
    assert got is not None
    assert got.price == Decimal("2168.5")
    assert got.quantity == 2
    assert got.created_at == o.created_at
    assert store.get_order_by_client_id("c-1") is not None

    updated = Order(
        order_id="o-1", client_order_id="c-1", symbol="IMOEXF", side=Side.BUY,
        order_type=OrderType.LIMIT, quantity=2, price=Decimal("2168.5"),
        status=OrderStatus.FILLED, filled_quantity=Decimal("2"),
        created_at=o.created_at, updated_at=o.updated_at,
    )
    store.upsert_order(updated)
    o2 = store.get_order("o-1")
    assert o2 is not None and o2.status is OrderStatus.FILLED


def test_fill_and_position_roundtrip(store: StateStore) -> None:
    ts = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    store.upsert_order(_order())
    store.add_fill(Fill("f-1", "o-1", "IMOEXF", Side.BUY, Decimal("2"), Decimal("2168.5"),
                        Decimal("1.08"), ts))
    fills = store.list_fills()
    assert len(fills) == 1
    assert fills[0].price == Decimal("2168.5")
    assert store.fills_for_order("o-1")[0].fill_id == "f-1"

    store.upsert_position(Position("IMOEXF", Decimal("2"), Decimal("2168.5"), ts, Decimal("0")))
    pos = store.get_position("IMOEXF")
    assert pos is not None and pos.quantity == Decimal("2")
    assert pos.avg_price == Decimal("2168.5")
    store.upsert_position(Position("IMOEXF", Decimal("0"), Decimal("0"), ts, Decimal("12.30")))
    pos2 = store.get_position("IMOEXF")
    assert pos2 is not None and pos2.realized_pnl == Decimal("12.30")


def test_events_equity_and_config_versions(store: StateStore, clock: FakeClock) -> None:
    store.append_event("test.event", {"a": 1}, ts=clock.now())
    events = store.list_events()
    assert events[0]["event"] == "test.event"
    assert events[0]["payload"] == {"a": 1}

    store.add_equity(clock.now(), Decimal("200000"), note="start")
    assert store.list_equity()[0]["equity"] == Decimal("200000")

    store.save_config_version("v1", clock.now(), {"mode": "PAPER"})
    versions = list(store.list_config_versions())
    assert versions[0]["version"] == "v1"

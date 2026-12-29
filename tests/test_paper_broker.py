from __future__ import annotations

from decimal import Decimal

import pytest

from hats.broker.base import InstrumentNotFoundError, OrderNotFoundError
from hats.broker.paper import PaperBroker
from hats.core.clock import FakeClock
from hats.core.models import Instrument, OrderRequest, OrderStatus, OrderType, Side
from hats.storage.store import StateStore


def _broker(store: StateStore, clock: FakeClock, imoexf: Instrument) -> PaperBroker:
    b = PaperBroker(store, clock, {"IMOEXF": imoexf})
    b.set_price("IMOEXF", Decimal("2168"))
    return b


async def test_market_buy_fills_and_updates_position(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    order = await b.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 2))
    assert order.status is OrderStatus.FILLED
    assert order.filled_quantity == Decimal("2")
    pos = store.get_position("IMOEXF")
    assert pos is not None
    assert pos.quantity == Decimal("2")
    assert pos.avg_price == Decimal("2168")
    fills = store.list_fills()
    assert len(fills) == 1
    # commission = 2168 * 10 (point value) * 2 * 0.00025 = 10.84
    assert fills[0].commission == Decimal("10.84")


async def test_average_price_and_realized_pnl(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    await b.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 2))
    b.set_price("IMOEXF", Decimal("2170"))
    await b.place_order(OrderRequest("c2", "IMOEXF", Side.BUY, OrderType.MARKET, 2))
    pos = store.get_position("IMOEXF")
    assert pos.quantity == Decimal("4")
    assert pos.avg_price == Decimal("2169")

    b.set_price("IMOEXF", Decimal("2172"))
    await b.place_order(OrderRequest("c3", "IMOEXF", Side.SELL, OrderType.MARKET, 3))
    pos = store.get_position("IMOEXF")
    assert pos.quantity == Decimal("1")
    assert pos.avg_price == Decimal("2169")
    assert pos.realized_pnl == Decimal("90")  # (2172-2169)*3*10 (point value)


async def test_short_close_realized_pnl(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    b.set_price("IMOEXF", Decimal("2170"))
    await b.place_order(OrderRequest("s1", "IMOEXF", Side.SELL, OrderType.MARKET, 2))
    pos = store.get_position("IMOEXF")
    assert pos.quantity == Decimal("-2")
    b.set_price("IMOEXF", Decimal("2166"))
    await b.place_order(OrderRequest("s2", "IMOEXF", Side.BUY, OrderType.MARKET, 2))
    pos = store.get_position("IMOEXF")
    assert pos.quantity == Decimal("0")
    assert pos.realized_pnl == Decimal("80")  # (2170-2166)*2*10


async def test_flip_sets_new_average(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    await b.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 1))
    b.set_price("IMOEXF", Decimal("2160"))
    await b.place_order(OrderRequest("c2", "IMOEXF", Side.SELL, OrderType.MARKET, 3))
    pos = store.get_position("IMOEXF")
    assert pos.quantity == Decimal("-2")
    assert pos.avg_price == Decimal("2160")


async def test_duplicate_client_order_id_is_idempotent(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    first = await b.place_order(OrderRequest("dup", "IMOEXF", Side.BUY, OrderType.MARKET, 1))
    second = await b.place_order(OrderRequest("dup", "IMOEXF", Side.BUY, OrderType.MARKET, 1))
    assert first.order_id == second.order_id
    assert len(store.list_fills()) == 1
    assert store.get_position("IMOEXF").quantity == Decimal("1")


async def test_limit_order_stays_new_and_can_be_canceled(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    order = await b.place_order(
        OrderRequest("l1", "IMOEXF", Side.BUY, OrderType.LIMIT, 1, price=Decimal("2100"))
    )
    assert order.status is OrderStatus.NEW
    assert store.list_fills() == []
    assert await b.cancel_order(order.order_id) is True
    assert store.get_order(order.order_id).status is OrderStatus.CANCELED
    assert await b.cancel_order(order.order_id) is False
    with pytest.raises(OrderNotFoundError):
        await b.cancel_order("missing")


async def test_unknown_symbol_rejected(store, clock, imoexf):
    b = _broker(store, clock, imoexf)
    with pytest.raises(InstrumentNotFoundError):
        await b.place_order(OrderRequest("x", "NOPE", Side.BUY, OrderType.MARKET, 1))


async def test_market_order_without_price_raises(store, clock, imoexf):
    b = PaperBroker(store, clock, {"IMOEXF": imoexf})
    from hats.broker.base import BrokerUnavailableError

    with pytest.raises(BrokerUnavailableError):
        await b.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 1))

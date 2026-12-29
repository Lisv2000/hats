"""PAPER broker: simulated execution, persisted in the local state store.

No network calls are made for execution. Market orders fill immediately at the
last known price (plus optional slippage); limit orders are accepted and stay NEW
(the matching engine is implemented in the execution stage).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal

from hats.broker.base import (
    Broker,
    BrokerUnavailableError,
    InstrumentNotFoundError,
    OrderNotFoundError,
)
from hats.core.clock import Clock
from hats.core.models import (
    Candle,
    Fill,
    Instrument,
    Order,
    OrderBook,
    OrderRequest,
    OrderStatus,
    OrderType,
    Position,
    Side,
    Timeframe,
)
from hats.storage.store import StateStore

DEFAULT_COMMISSION_RATE = Decimal("0.00025")


class PaperBroker(Broker):
    name = "paper"

    def __init__(
        self,
        store: StateStore,
        clock: Clock,
        instruments: Mapping[str, Instrument],
        *,
        market_data: Broker | None = None,
        commission_rate: Decimal = DEFAULT_COMMISSION_RATE,
        slippage_ticks: int = 0,
    ) -> None:
        self._store = store
        self._clock = clock
        self._instruments = dict(instruments)
        self._market_data = market_data
        self._commission_rate = commission_rate
        self._slippage_ticks = slippage_ticks
        self._prices: dict[str, Decimal] = {}

    # ------------------------------------------------------------- helpers
    def set_price(self, symbol: str, price: Decimal) -> None:
        self._prices[symbol] = price

    def _instrument(self, symbol: str) -> Instrument:
        inst = self._instruments.get(symbol)
        if inst is None:
            raise InstrumentNotFoundError(f"unknown symbol: {symbol}")
        return inst

    # -------------------------------------------------------- read (market)
    async def get_instrument(self, symbol: str) -> Instrument:
        if symbol in self._instruments:
            return self._instruments[symbol]
        if self._market_data is not None:
            return await self._market_data.get_instrument(symbol)
        raise InstrumentNotFoundError(f"unknown symbol: {symbol}")

    async def get_candles(
        self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime
    ) -> list[Candle]:
        if self._market_data is None:
            raise BrokerUnavailableError("paper broker: market data source is not configured")
        return await self._market_data.get_candles(symbol, timeframe, start, end)

    async def get_last_price(self, symbol: str) -> Decimal:
        if symbol in self._prices:
            return self._prices[symbol]
        if self._market_data is not None:
            return await self._market_data.get_last_price(symbol)
        raise BrokerUnavailableError(f"paper broker: no price for {symbol}")

    async def get_order_book(self, symbol: str, depth: int = 5) -> OrderBook:
        if self._market_data is not None:
            return await self._market_data.get_order_book(symbol, depth)
        raise BrokerUnavailableError("paper broker: market data source is not configured")

    # ------------------------------------------------------- read (account)
    async def get_positions(self) -> list[Position]:
        return self._store.list_positions()

    async def get_orders(self) -> list[Order]:
        return self._store.list_orders()

    async def get_stop_orders(self) -> list[Order]:
        return []

    # -------------------------------------------------------------- trading
    def _apply_fill(self, order: Order, price: Decimal, now: datetime) -> Order:
        point_value = self._instrument(order.symbol).point_value
        signed = Decimal(order.quantity) if order.side is Side.BUY else -Decimal(order.quantity)
        prev = self._store.get_position(order.symbol)
        prev_qty = prev.quantity if prev else Decimal("0")
        prev_avg = prev.avg_price if prev else Decimal("0")
        prev_realized = prev.realized_pnl if prev else Decimal("0")

        new_qty = prev_qty + signed
        realized = prev_realized
        if prev_qty == 0 or (prev_qty > 0) == (signed > 0):
            if new_qty == 0:
                avg = Decimal("0")
            else:
                avg = (abs(prev_qty) * prev_avg + abs(signed) * price) / abs(new_qty)
        else:
            closing = min(abs(prev_qty), abs(signed))
            direction = Decimal("1") if prev_qty > 0 else Decimal("-1")
            realized = prev_realized + (price - prev_avg) * closing * direction * point_value
            if new_qty == 0:
                avg = Decimal("0")
            elif abs(signed) > abs(prev_qty):
                avg = price
            else:
                avg = prev_avg

        pos = Position(symbol=order.symbol, quantity=new_qty, avg_price=avg, updated_at=now,
                       realized_pnl=realized)
        self._store.upsert_position(pos)

        commission = (price * point_value * Decimal(order.quantity) * self._commission_rate).quantize(
            Decimal("0.01"))
        fill = Fill(
            fill_id=str(uuid.uuid4()),
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=Decimal(order.quantity),
            price=price,
            commission=commission,
            ts=now,
        )
        self._store.add_fill(fill)
        self._store.append_event(
            "order.filled",
            {
                "order_id": order.order_id,
                "symbol": order.symbol,
                "side": order.side.value,
                "quantity": order.quantity,
                "price": str(price),
                "commission": str(commission),
            },
            ts=now,
        )
        return Order(
            order_id=order.order_id,
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=order.price,
            stop_price=order.stop_price,
            status=OrderStatus.FILLED,
            filled_quantity=Decimal(order.quantity),
            created_at=order.created_at,
            updated_at=now,
        )

    async def place_order(self, request: OrderRequest) -> Order:
        self._instrument(request.symbol)
        existing = self._store.get_order_by_client_id(request.client_order_id)
        if existing is not None:
            return existing

        now = self._clock.now()
        order = Order(
            order_id=str(uuid.uuid4()),
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            quantity=request.quantity,
            price=request.price,
            stop_price=request.stop_price,
            status=OrderStatus.NEW,
            created_at=now,
            updated_at=now,
        )
        self._store.upsert_order(order)
        if request.order_type is OrderType.MARKET:
            price = await self.get_last_price(request.symbol)
            if self._slippage_ticks:
                inst = self._instrument(request.symbol)
                slip = inst.min_price_increment * self._slippage_ticks
                price = price + slip if request.side is Side.BUY else price - slip
            order = self._apply_fill(order, price, now)
            self._store.upsert_order(order)
        return order

    async def cancel_order(self, order_id: str) -> bool:
        order = self._store.get_order(order_id)
        if order is None:
            raise OrderNotFoundError(order_id)
        if order.status is not OrderStatus.NEW:
            return False
        now = self._clock.now()
        canceled = Order(
            order_id=order.order_id,
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=order.price,
            stop_price=order.stop_price,
            status=OrderStatus.CANCELED,
            filled_quantity=order.filled_quantity,
            created_at=order.created_at,
            updated_at=now,
        )
        self._store.upsert_order(canceled)
        return True

"""Domain models: enums, instrument, candle, orders, fills, positions.

All money/quantity values are Decimal; all timestamps are timezone-aware UTC datetimes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class OrderStatus(StrEnum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


class Timeframe(StrEnum):
    M1 = "1m"
    M2 = "2m"
    M3 = "3m"
    M5 = "5m"
    M10 = "10m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H2 = "2h"
    H4 = "4h"
    D1 = "1d"
    W1 = "1w"
    MN1 = "1M"


def ensure_utc(dt: datetime) -> datetime:
    """Return a timezone-aware UTC datetime; naive datetimes are rejected."""
    if dt.tzinfo is None:
        raise ValueError("naive datetime is not allowed; use timezone-aware UTC")
    return dt.astimezone(UTC)


def to_decimal(value: Any) -> Decimal:
    """Convert int/str/Decimal/float to Decimal without binary float noise."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise TypeError("bool is not a number")
    if isinstance(value, (int, str)):
        return Decimal(str(value))
    if isinstance(value, float):
        return Decimal(str(value))
    raise TypeError(f"unsupported numeric type: {type(value)!r}")


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    figi: str
    ticker: str
    class_code: str
    lot: int
    min_price_increment: Decimal
    point_value: Decimal
    uid: str | None = None
    currency: str = "RUB"
    initial_margin_buy: Decimal | None = None
    initial_margin_sell: Decimal | None = None
    is_perpetual: bool = False

    def __post_init__(self) -> None:
        if self.lot <= 0:
            raise ValueError("lot must be positive")
        if self.min_price_increment <= 0:
            raise ValueError("min_price_increment must be positive")
        if self.point_value <= 0:
            raise ValueError("point_value must be positive")


@dataclass(frozen=True, slots=True)
class Candle:
    symbol: str
    timeframe: Timeframe
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal("0")
    volume_buy: Decimal | None = None
    volume_sell: Decimal | None = None
    is_complete: bool = True

    def __post_init__(self) -> None:
        ensure_utc(self.open_time)
        if self.high < self.low:
            raise ValueError("candle high < low")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("candle OHLC is inconsistent")


@dataclass(frozen=True, slots=True)
class OrderBookLevel:
    price: Decimal
    quantity: Decimal


@dataclass(frozen=True, slots=True)
class OrderBook:
    symbol: str
    bids: tuple[OrderBookLevel, ...] = ()
    asks: tuple[OrderBookLevel, ...] = ()
    last_price: Decimal | None = None
    limit_up: Decimal | None = None
    limit_down: Decimal | None = None
    time: datetime | None = None

    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None


@dataclass(frozen=True, slots=True)
class OrderRequest:
    client_order_id: str
    symbol: str
    side: Side
    order_type: OrderType
    quantity: int
    price: Decimal | None = None
    stop_price: Decimal | None = None

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.order_type is OrderType.LIMIT and self.price is None:
            raise ValueError("LIMIT order requires price")
        if self.order_type is OrderType.MARKET and self.price is not None:
            raise ValueError("MARKET order must not carry price")


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    client_order_id: str
    symbol: str
    side: Side
    order_type: OrderType
    quantity: int
    status: OrderStatus
    created_at: datetime
    updated_at: datetime
    price: Decimal | None = None
    filled_quantity: Decimal = Decimal("0")
    stop_price: Decimal | None = None

    def __post_init__(self) -> None:
        ensure_utc(self.created_at)
        ensure_utc(self.updated_at)


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: str
    order_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal
    commission: Decimal
    ts: datetime

    def __post_init__(self) -> None:
        ensure_utc(self.ts)
        if self.quantity <= 0:
            raise ValueError("fill quantity must be positive")


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    quantity: Decimal
    avg_price: Decimal
    updated_at: datetime
    realized_pnl: Decimal = field(default=Decimal("0"))

    def __post_init__(self) -> None:
        ensure_utc(self.updated_at)

    @property
    def is_flat(self) -> bool:
        return self.quantity == 0

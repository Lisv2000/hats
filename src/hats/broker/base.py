"""Broker abstraction: common interface + typed errors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal

from hats.core.models import (
    Candle,
    Instrument,
    Order,
    OrderBook,
    OrderRequest,
    Position,
    Timeframe,
)


class BrokerError(Exception):
    """Base error for broker operations."""


class BrokerAuthError(BrokerError):
    """Authentication/authorisation failed (invalid token, forbidden)."""


class BrokerUnavailableError(BrokerError):
    """Transport error, timeout, rate limit after retries."""


class InstrumentNotFoundError(BrokerError):
    """Requested symbol is unknown for this broker."""


class OrderRejectedError(BrokerError):
    """Broker explicitly rejected the order."""


class OrderNotFoundError(BrokerError):
    """Order id is unknown."""


class LiveTradingDisabled(BrokerError):
    """Order placement requested while LIVE mode is not authorised."""


class Broker(ABC):
    """Asynchronous broker interface.

    Read operations are always allowed. Order placement/cancellation must be
    blocked by implementations unless LIVE is explicitly authorised (ADR-0002).
    """

    name: str = "base"

    @abstractmethod
    async def get_instrument(self, symbol: str) -> Instrument: ...

    @abstractmethod
    async def get_candles(
        self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime
    ) -> list[Candle]: ...

    @abstractmethod
    async def get_last_price(self, symbol: str) -> Decimal: ...

    @abstractmethod
    async def get_order_book(self, symbol: str, depth: int = 5) -> OrderBook: ...

    @abstractmethod
    async def get_positions(self) -> list[Position]: ...

    @abstractmethod
    async def get_orders(self) -> list[Order]: ...

    @abstractmethod
    async def get_stop_orders(self) -> list[Order]: ...

    @abstractmethod
    async def place_order(self, request: OrderRequest) -> Order: ...

    @abstractmethod
    async def cancel_order(self, order_id: str) -> bool: ...

    async def close(self) -> None:
        """Release resources (HTTP clients etc.)."""
        return None

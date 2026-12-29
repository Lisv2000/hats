from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from hats.core.models import (
    Candle,
    OrderRequest,
    OrderType,
    Side,
    Timeframe,
    ensure_utc,
    to_decimal,
)


def test_to_decimal_exact() -> None:
    assert to_decimal("0.1") + to_decimal("0.2") == Decimal("0.3")
    assert to_decimal(5) == Decimal("5")
    with pytest.raises(TypeError):
        to_decimal(True)


def test_ensure_utc_rejects_naive() -> None:
    with pytest.raises(ValueError):
        ensure_utc(datetime(2026, 1, 1, 12, 0))
    dt = ensure_utc(datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
    assert dt.tzinfo == UTC


def test_candle_validates_ohlc() -> None:
    t = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    c = Candle("IMOEXF", Timeframe.M5, t, Decimal("2168"), Decimal("2169"), Decimal("2167"), Decimal("2168.5"))
    assert c.high == Decimal("2169")
    with pytest.raises(ValueError):
        Candle("IMOEXF", Timeframe.M5, t, Decimal("2168"), Decimal("2160"), Decimal("2167"), Decimal("2168"))


def test_order_request_validation() -> None:
    with pytest.raises(ValueError):
        OrderRequest("id1", "IMOEXF", Side.BUY, OrderType.LIMIT, 1, price=None)
    with pytest.raises(ValueError):
        OrderRequest("id1", "IMOEXF", Side.BUY, OrderType.MARKET, 1, price=Decimal("100"))
    with pytest.raises(ValueError):
        OrderRequest("id1", "IMOEXF", Side.BUY, OrderType.MARKET, 0)

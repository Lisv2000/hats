from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from hats.broker.base import LiveTradingDisabled
from hats.broker.tbank import CHUNK_DAYS, INTERVAL_MAP, TInvestBroker
from hats.broker.tbank_mapping import (
    decimal_to_quotation,
    parse_candle,
    parse_utc,
    quotation_to_decimal,
)
from hats.core.models import OrderRequest, OrderType, Side, Timeframe

FUTURES_PAYLOAD = {
    "instruments": [
        {
            "figi": "FUTIMOEXF000",
            "ticker": "IMOEXF",
            "classCode": "SPBFUT",
            "lot": 1,
            "basicAssetSize": {"units": "10", "nano": 0},
            "minPriceIncrement": {"units": "0", "nano": 500000000},
            "initialMarginOnBuy": {"units": "2172", "nano": 150000000},
            "initialMarginOnSell": {"units": "2173", "nano": 340000000},
            "expirationDate": "2099-12-31T00:00:00Z",
            "currency": "rub",
            "ticker_uid": "x",
        }
    ]
}

CANDLE = {
    "open": {"units": "2193", "nano": "0"},
    "high": {"units": "2193", "nano": "500000000"},
    "low": {"units": "2190", "nano": "500000000"},
    "close": {"units": "2192", "nano": "0"},
    "volume": "10423",
    "time": "2026-12-28T08:55:00Z",
    "isComplete": True,
    "candleSource": "CANDLE_SOURCE_EXCHANGE",
    "volumeBuy": "4429",
    "volumeSell": "5994",
}


def test_quotation_conversion() -> None:
    assert quotation_to_decimal({"units": "2193", "nano": 500000000}) == Decimal("2193.5")
    assert quotation_to_decimal({"units": "0", "nano": -500000000}) == Decimal("-0.5")
    assert quotation_to_decimal(None) == Decimal("0")
    q = decimal_to_quotation(Decimal("2168.5"))
    assert quotation_to_decimal(q) == Decimal("2168.5")


def test_parse_candle_and_time() -> None:
    c = parse_candle(CANDLE, "IMOEXF", Timeframe.M5)
    assert c.open_time == datetime(2026, 12, 28, 8, 55, tzinfo=UTC)
    assert c.close == Decimal("2192")
    assert c.volume_buy == Decimal("4429")
    assert c.volume_sell == Decimal("5994")
    assert c.is_complete is True
    assert parse_utc("2026-12-29T05:02:31.964749038Z").tzinfo == UTC


def test_interval_map_matches_probe() -> None:
    assert INTERVAL_MAP[Timeframe.M1] == 1
    assert INTERVAL_MAP[Timeframe.M5] == 2
    assert INTERVAL_MAP[Timeframe.M15] == 3
    assert INTERVAL_MAP[Timeframe.H1] == 4
    assert INTERVAL_MAP[Timeframe.D1] == 5
    assert INTERVAL_MAP[Timeframe.M2] == 6
    assert INTERVAL_MAP[Timeframe.M3] == 7
    assert INTERVAL_MAP[Timeframe.M10] == 8
    assert INTERVAL_MAP[Timeframe.M30] == 9
    assert INTERVAL_MAP[Timeframe.H2] == 10
    assert INTERVAL_MAP[Timeframe.H4] == 11
    assert INTERVAL_MAP[Timeframe.W1] == 12
    assert INTERVAL_MAP[Timeframe.MN1] == 13
    assert CHUNK_DAYS[Timeframe.M5] <= 2


def test_get_instrument_parses_imoexf() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("InstrumentsService/Futures")
        return httpx.Response(200, json=FUTURES_PAYLOAD)

    broker = TInvestBroker(token="t", transport=httpx.MockTransport(handler))
    inst = asyncio_run(broker.get_instrument("IMOEXF"))
    assert inst.figi == "FUTIMOEXF000"
    assert inst.lot == 1
    assert inst.min_price_increment == Decimal("0.5")
    assert inst.point_value == Decimal("10")
    assert inst.initial_margin_buy == Decimal("2172.15")
    assert inst.is_perpetual is True


def test_get_candles_adapts_window_on_max_period_error() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        if request.url.path.endswith("InstrumentsService/Futures"):
            return httpx.Response(200, json=FUTURES_PAYLOAD)
        assert request.url.path.endswith("MarketDataService/GetCandles")
        calls["n"] += 1
        start = datetime.fromisoformat(body["from"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(body["to"].replace("Z", "+00:00"))
        if (end - start).days >= 2:
            return httpx.Response(
                400, json={"code": 3, "message": "The maximum request period for the given candle interval has been exceeded"}
            )
        return httpx.Response(200, json={"candles": [CANDLE]})

    broker = TInvestBroker(token="t", transport=httpx.MockTransport(handler))
    start = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 29, 0, 0, tzinfo=UTC)
    candles = asyncio_run(broker.get_candles("IMOEXF", Timeframe.M5, start, end))
    assert calls["n"] >= 2
    assert len(candles) == 1
    assert candles[0].close == Decimal("2192")


def test_order_placement_is_blocked_outside_live() -> None:
    called = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        called["n"] += 1
        return httpx.Response(200, json={})

    broker = TInvestBroker(token="t", mode="PAPER", transport=httpx.MockTransport(handler))
    with pytest.raises(LiveTradingDisabled):
        asyncio_run(broker.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 1)))
    assert called["n"] == 0


def test_live_requires_confirmation_flag() -> None:
    broker = TInvestBroker(token="t", mode="LIVE", live_confirmed=False, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(LiveTradingDisabled):
        asyncio_run(broker.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 1)))


def test_live_confirmed_sends_post_order() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("InstrumentsService/Futures"):
            return httpx.Response(200, json=FUTURES_PAYLOAD)
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content or b"{}")
        return httpx.Response(200, json={"orderId": "11111111-2222-3333-4444-555555555555"})

    broker = TInvestBroker(
        token="t", account_id="acc", mode="LIVE", live_confirmed=True, transport=httpx.MockTransport(handler)
    )
    order = asyncio_run(broker.place_order(OrderRequest("c1", "IMOEXF", Side.BUY, OrderType.MARKET, 1)))
    assert order.order_id == "11111111-2222-3333-4444-555555555555"
    assert seen["path"].endswith("OrdersService/PostOrder")
    assert seen["body"]["quantity"] == "1"
    assert seen["body"]["direction"] == "ORDER_DIRECTION_BUY"


def test_get_positions_parses_portfolio() -> None:
    payload = {
        "positions": [
            {
                "figi": "FUTIMOEXF000",
                "ticker": "IMOEXF",
                "quantity": {"units": "2", "nano": 0},
                "averagePositionPricePt": {"units": "2168", "nano": 0},
            },
            {"figi": "RUB000UTSTOM", "ticker": "", "quantity": {"units": "0", "nano": 0}},
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    broker = TInvestBroker(token="t", account_id="acc", transport=httpx.MockTransport(handler))
    positions = asyncio_run(broker.get_positions())
    assert len(positions) == 1
    assert positions[0].symbol == "IMOEXF"
    assert positions[0].quantity == Decimal("2")
    assert positions[0].avg_price == Decimal("2168")


def asyncio_run(coro):  # type: ignore[no-untyped-def]
    import asyncio

    return asyncio.run(coro)

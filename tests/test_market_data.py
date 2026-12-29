from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from hats.broker.base import Broker
from hats.core.models import Candle, Instrument, Order, OrderBook, OrderRequest, Position, Timeframe
from hats.market_data.candle_builder import aggregate, floor_time, is_closed
from hats.market_data.capability_registry import (
    CapabilityState,
    DataCapabilityRegistry,
    DataUnavailableError,
)
from hats.market_data.data_validator import is_stale, validate_candles
from hats.market_data.historical_loader import HistoricalLoader


def make_candles(n: int = 10, start: datetime | None = None) -> list[Candle]:
    t0 = start or datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    out = []
    for i in range(n):
        price = Decimal("2168") + Decimal(i) * Decimal("0.5")
        out.append(
            Candle(
                symbol="IMOEXF",
                timeframe=Timeframe.M1,
                open_time=t0 + timedelta(minutes=i),
                open=price,
                high=price + Decimal("1"),
                low=price - Decimal("1"),
                close=price + Decimal("0.5"),
                volume=Decimal("10") + i,
                volume_buy=Decimal("6"),
                volume_sell=Decimal("4"),
                is_complete=True,
            )
        )
    return out


def test_floor_time_and_is_closed():
    t = datetime(2026, 12, 29, 7, 3, 30, tzinfo=UTC)
    assert floor_time(t, Timeframe.M5) == datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    assert floor_time(t, Timeframe.H1) == datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    c = make_candles(1)[0]
    assert is_closed(c, datetime(2026, 12, 29, 7, 1, tzinfo=UTC), Timeframe.M1) is True
    assert is_closed(c, datetime(2026, 12, 29, 7, 0, 30, tzinfo=UTC), Timeframe.M1) is False


def test_aggregate_1m_to_5m():
    candles = make_candles(10)
    agg = aggregate(candles, Timeframe.M5)
    assert len(agg) == 2
    first = agg[0]
    assert first.open_time == datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    assert first.open == candles[0].open
    assert first.close == candles[4].close
    assert first.high == max(c.high for c in candles[:5])
    assert first.low == min(c.low for c in candles[:5])
    assert first.volume == sum(c.volume for c in candles[:5])
    assert first.volume_buy == Decimal("30")
    assert agg[1].open_time == datetime(2026, 12, 29, 7, 5, tzinfo=UTC)
    assert first.timeframe is Timeframe.M5


def test_validate_detects_problems():
    candles = make_candles(6)
    rep = validate_candles(candles, Timeframe.M1)
    assert rep.ok and rep.duplicates == 0 and rep.gaps == 0

    with_dup = candles + [candles[0]]
    rep2 = validate_candles(with_dup, Timeframe.M1)
    assert rep2.duplicates == 1 and rep2.ok is False

    shuffled = [candles[1], candles[0], *candles[2:]]
    assert validate_candles(shuffled, Timeframe.M1).out_of_order is True

    gapped = [candles[0], candles[4], candles[5]]
    rep3 = validate_candles(gapped, Timeframe.M1)
    assert rep3.gaps == 1 and rep3.largest_gap_minutes == 4.0


def test_is_stale():
    now = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    assert is_stale(datetime(2026, 12, 29, 9, 55, tzinfo=UTC), now, Timeframe.M5) is False
    assert is_stale(datetime(2026, 12, 29, 9, 40, tzinfo=UTC), now, Timeframe.M5) is True


def test_capability_registry():
    reg = DataCapabilityRegistry()
    reg.register("candles_5m", CapabilityState.OK, "n=1000")
    reg.register("orderbook", CapabilityState.MISSING, "no stream")
    assert reg.is_ok("candles_5m") is True
    assert reg.require("candles_5m").state is CapabilityState.OK
    with pytest.raises(DataUnavailableError):
        reg.require("orderbook")
    with pytest.raises(DataUnavailableError):
        reg.require("unknown")
    snap = reg.snapshot()
    assert snap["orderbook"]["state"] == "MISSING"


class _FakeBroker(Broker):
    name = "fake"

    def __init__(self, candles: list[Candle]) -> None:
        self.candles = candles
        self.calls = 0

    async def get_instrument(self, symbol: str) -> Instrument:  # pragma: no cover
        raise NotImplementedError

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        self.calls += 1
        return [c for c in self.candles if start <= c.open_time <= end]

    async def get_last_price(self, symbol: str) -> Decimal:  # pragma: no cover
        raise NotImplementedError

    async def get_order_book(self, symbol: str, depth: int = 5) -> OrderBook:  # pragma: no cover
        raise NotImplementedError

    async def get_positions(self) -> list[Position]:  # pragma: no cover
        raise NotImplementedError

    async def get_orders(self) -> list[Order]:  # pragma: no cover
        raise NotImplementedError

    async def get_stop_orders(self) -> list[Order]:  # pragma: no cover
        raise NotImplementedError

    async def place_order(self, request: OrderRequest) -> Order:  # pragma: no cover
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> bool:  # pragma: no cover
        raise NotImplementedError


async def test_historical_loader_caches_and_slices(tmp_path: Path) -> None:
    candles = make_candles(10)
    broker = _FakeBroker(candles)
    loader = HistoricalLoader(broker, tmp_path, "IMOEXF")
    start = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    end = datetime(2026, 12, 29, 7, 9, tzinfo=UTC)
    got = await loader.load(Timeframe.M1, start, end)
    assert len(got) == 10
    assert broker.calls == 1
    assert loader.cache_path(Timeframe.M1).exists()

    again = await loader.load(Timeframe.M1, start, end)
    assert len(again) == 10
    assert broker.calls == 1  # served from cache

    sub = await loader.load(Timeframe.M1, start + timedelta(minutes=2), start + timedelta(minutes=4))
    assert len(sub) == 3
    assert broker.calls == 1

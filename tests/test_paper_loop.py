from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from hats.app import ControlFile, ControlState, LoopSettings, PaperLoop, SignalSnapshot
from hats.broker.base import Broker
from hats.broker.paper import PaperBroker
from hats.core.clock import FakeClock
from hats.core.config import load_config
from hats.core.models import Candle, Instrument, Timeframe
from hats.storage.store import StateStore

CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.yaml"
INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"))


class StubMarket(Broker):
    name = "stub"

    def __init__(self, candles: list[Candle], price: Decimal) -> None:
        self._candles = candles
        self._price = price

    def set_price(self, price: Decimal) -> None:
        self._price = price

    def push_bar(self, close: Decimal) -> None:
        """Append a new consistent M5 bar: open = previous close, high/low = [min, max]."""
        last = self._candles[-1]
        op = last.close
        self._candles.append(Candle("IMOEXF", Timeframe.M5, last.open_time + timedelta(minutes=5), op,
                                    max(op, close), min(op, close), close, Decimal("1000"),
                                    Decimal("600"), Decimal("400")))
        self._price = close

    def set_last_close(self, price: Decimal) -> None:
        last = self._candles[-1]
        high = max(last.open, price, last.high)
        low = min(last.open, price, last.low)
        self._candles[-1] = Candle(last.symbol, last.timeframe, last.open_time, last.open, high, low, price,
                                   last.volume, last.volume_buy, last.volume_sell)
        self._price = price

    async def get_instrument(self, symbol: str) -> Instrument:
        return INSTRUMENT

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        return self._candles

    async def get_last_price(self, symbol: str) -> Decimal:
        return self._price

    async def get_order_book(self, symbol: str, depth: int = 5):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_positions(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_orders(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_stop_orders(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def place_order(self, request):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError


def _candles(start: datetime, n: int, base: float = 2100.0, step: float = 0.05) -> list[Candle]:
    out: list[Candle] = []
    for i in range(n):
        c = base + i * step
        out.append(Candle("IMOEXF", Timeframe.M5, start + timedelta(minutes=5 * i), Decimal(str(round(c, 2))),
                          Decimal(str(round(c + 1, 2))), Decimal(str(round(c - 1, 2))), Decimal(str(round(c, 2))),
                          Decimal("1000"), Decimal("600"), Decimal("400")))
    return out


@pytest.mark.asyncio
async def test_paper_loop_opens_holds_and_exits(tmp_path: Path) -> None:
    cfg = load_config(CONFIG)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    candles = _candles(now - timedelta(minutes=5 * 120), 130)
    price = Decimal(str(candles[-1].close))
    market = StubMarket(candles, price)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    broker.set_price("IMOEXF", price)
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000"), cooldown_minutes=60),
                     signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                     m15_score_fn=lambda _df: (80.0, 0.0),
                     state_path=tmp_path / "loop_state.json")

    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    assert r1["side"] == "LONG"
    qty = int(str(r1["qty"]))
    assert qty > 0
    pos = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos.quantity == Decimal(qty)

    # price rises by ~0.47% (> 0.25%): добор of the second part, stop -> breakeven
    up = price + Decimal("10")
    market.push_bar(up)
    broker.set_price("IMOEXF", up)
    clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] == "added"
    assert int(str(r2["qty"])) == int(str(r1["target"])) - qty
    stop_be = Decimal(str(r2["stop"]))
    assert stop_be > Decimal(str(r1["stop"]))
    avg = Decimal(str(r2["avg"]))
    assert abs(stop_be - avg * Decimal("1.0005")) < Decimal("0.01")  # breakeven = avg * (1 + 2*0.025%)
    pos_added = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos_added.quantity == Decimal(int(str(r1["target"])))

    # further rise: no second add, trailing keeps tightening
    up2 = up + Decimal("5")
    market.push_bar(up2)
    broker.set_price("IMOEXF", up2)
    clock.advance(300)
    r3 = await loop.run_once()
    assert r3["action"] == "hold"
    assert Decimal(str(r3["stop"])) >= stop_be

    # bar opens above the stop and sells off through it -> exit is filled AT the stop price
    down = price - Decimal("50")
    market.push_bar(down)
    broker.set_price("IMOEXF", down)
    clock.advance(300)
    r4 = await loop.run_once()
    assert r4["action"] == "exit_stop"
    assert Decimal(str(r4["price"])) == Decimal(str(r3["stop"]))
    pos2 = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos2.quantity == 0

    # cooldown blocks an immediate re-entry
    clock.advance(60)
    r5 = await loop.run_once()
    assert r5["action"] == "cooldown"
    store.close()


@pytest.mark.asyncio
async def test_paper_loop_no_data(tmp_path: Path) -> None:
    cfg = load_config(CONFIG)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    candles = _candles(now - timedelta(minutes=60), 5)
    market = StubMarket(candles, Decimal("2100"))
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market)
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                     state_path=tmp_path / "loop_state.json")
    rep = await loop.run_once()
    assert rep["action"] == "no_data"
    assert await broker.get_positions() == []
    store.close()


@pytest.mark.asyncio
async def test_paper_loop_respects_control_file(tmp_path: Path) -> None:
    cfg = load_config(CONFIG)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    candles = _candles(now - timedelta(minutes=5 * 120), 130)
    price = Decimal(str(candles[-1].close))
    market = StubMarket(candles, price)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    broker.set_price("IMOEXF", price)
    control = ControlFile(tmp_path / "control.json")
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000")),
                     signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                     state_path=tmp_path / "loop_state.json",
                     control_path=tmp_path / "control.json")

    control.write(ControlState(state="PAUSE"))
    r0 = await loop.run_once()
    assert r0["action"] == "paused"
    assert await broker.get_positions() == []

    control.write(ControlState(state="RUN"))
    r1 = await loop.run_once()
    assert r1["action"] == "opened"

    control.write(ControlState(state="RUN", emergency_close=True))
    r2 = await loop.run_once()
    assert r2["action"] == "emergency_exit"
    pos = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos.quantity == 0

    # emergency_close flag still set: no new entry
    r3 = await loop.run_once()
    assert r3["action"] == "paused"
    store.close()


@pytest.mark.asyncio
async def test_second_entry_needs_m15_and_breakeven_math(tmp_path: Path) -> None:
    cfg = load_config(CONFIG)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    candles = _candles(now - timedelta(minutes=5 * 120), 130)
    price = Decimal(str(candles[-1].close))
    market = StubMarket(candles, price)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    broker.set_price("IMOEXF", price)
    m15 = {"score": 0.0}
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000")),
                     signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                     m15_score_fn=lambda _df: (m15["score"], 0.0),
                     state_path=tmp_path / "loop_state.json")

    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    first_qty = int(str(r1["qty"]))
    target = int(str(r1["target"]))
    assert target == 2 * first_qty

    # price in profit by ~0.47% but NO M15 confirmation -> no add
    up = price + Decimal("10")
    market.push_bar(up)
    broker.set_price("IMOEXF", up)
    clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] == "hold"
    pos_now = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos_now.quantity == Decimal(first_qty)

    # next bar (slightly higher) — the stop now lives in this new bar
    up_next = up + Decimal("1")
    market.push_bar(up_next)
    broker.set_price("IMOEXF", up_next)
    clock.advance(300)

    # M15 confirmation arrives -> second entry, stop moves to breakeven
    m15["score"] = 80.0
    r3 = await loop.run_once()
    assert r3["action"] == "added"
    assert int(str(r3["qty"])) == target - first_qty
    avg = Decimal(str(r3["avg"]))
    stop = Decimal(str(r3["stop"]))
    # breakeven or better: trailing (applied before the add, as in run_backtest) may already be tighter
    assert stop >= avg * Decimal("1.0005") - Decimal("0.01")
    assert stop - avg * Decimal("1.0005") < Decimal("2")

    # price returns exactly to the breakeven stop -> exit at the stop with ~0 result (not a loss)
    market.push_bar(stop)
    broker.set_price("IMOEXF", stop)
    clock.advance(300)
    r4 = await loop.run_once()
    assert r4["action"] == "exit_stop"
    pos = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos.quantity == 0
    fees_rub = sum((f.commission for f in store.list_fills()), Decimal("0"))
    assert pos.realized_pnl >= fees_rub - Decimal("5")  # breakeven or better: no loss after the add
    store.close()


@pytest.mark.asyncio
async def test_first_entry_uses_m15_when_configured(tmp_path: Path) -> None:
    cfg = load_config(CONFIG)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    candles = _candles(now - timedelta(minutes=5 * 120), 130)
    price = Decimal(str(candles[-1].close))
    market = StubMarket(candles, price)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    broker.set_price("IMOEXF", price)
    # M5 score is 0 (no signal), M15 score is 80 -> entry must come from M15
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000"), entry_timeframe="M15"),
                     signal_fn=lambda _df: SignalSnapshot(0.0, 0.0, Decimal("2.0")),
                     m15_score_fn=lambda _df: (80.0, 0.0),
                     state_path=tmp_path / "loop_state.json")
    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    assert r1["side"] == "LONG"
    assert "atr" in r1
    # with M15 signal 0 and M5 signal 80 (but entry TF is M15) -> no entry
    loop2 = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                      settings=LoopSettings(starting_equity=Decimal("400000"), entry_timeframe="M15"),
                      signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                      m15_score_fn=lambda _df: (0.0, 0.0),
                      state_path=tmp_path / "loop_state2.json")
    r2 = await loop2.run_once()
    assert r2["action"] in ("hold", "no_signal")
    store.close()

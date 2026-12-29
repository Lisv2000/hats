"""Phase 6A.3 — Live trading integration tests: order lifecycle, live loop on the Unified Core, fault injection."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from hats.app.live_loop import LiveLoop, LiveSettings
from hats.app.paper_loop import SignalSnapshot
from hats.broker.base import Broker, BrokerUnavailableError, LiveTradingDisabled, OrderRejectedError
from hats.broker.paper import PaperBroker
from hats.core.clock import FakeClock
from hats.core.config import load_config
from hats.core.models import Candle, Instrument, Order, OrderRequest, OrderStatus, Timeframe
from hats.core.trading_core import Action
from hats.execution.order_state import OrderState, OrderStateError, OrderTracker
from hats.storage.store import StateStore

CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.yaml"


def _instrument(go: Decimal | None = Decimal("20000")) -> Instrument:
    return Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                      min_price_increment=Decimal("0.5"), point_value=Decimal("10"), initial_margin_buy=go)


def _candles(start: datetime, n: int, base: float = 2100.0, step: float = 0.05) -> list[Candle]:
    out: list[Candle] = []
    for i in range(n):
        c = base + i * step
        out.append(Candle("IMOEXF", Timeframe.M5, start + timedelta(minutes=5 * i), Decimal(str(round(c, 2))),
                          Decimal(str(round(c + 1, 2))), Decimal(str(round(c - 1, 2))), Decimal(str(round(c, 2))),
                          Decimal("1000"), Decimal("600"), Decimal("400")))
    return out


class Market(Broker):
    name = "stub"

    def __init__(self, candles: list[Candle], price: Decimal) -> None:
        self._candles = candles
        self._price = price
        self.fail = False

    def set_price(self, price: Decimal) -> None:
        self._price = price

    def push_bar(self, close: Decimal) -> None:
        last = self._candles[-1]
        op = last.close
        self._candles.append(Candle("IMOEXF", Timeframe.M5, last.open_time + timedelta(minutes=5), op,
                                    max(op, close), min(op, close), close, Decimal("1000"),
                                    Decimal("600"), Decimal("400")))
        self._price = close

    async def get_instrument(self, symbol: str) -> Instrument:
        return Env.INSTRUMENT if hasattr(Env, "INSTRUMENT") else _instrument()

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        if self.fail:
            raise BrokerUnavailableError("connection lost")
        return self._candles

    async def get_last_price(self, symbol: str) -> Decimal:
        return self._price

    async def get_order_book(self, symbol: str, depth: int = 5) -> Any:
        raise NotImplementedError

    async def get_positions(self) -> Any:
        raise NotImplementedError

    async def get_orders(self) -> Any:
        raise NotImplementedError

    async def get_stop_orders(self) -> Any:
        raise NotImplementedError

    async def place_order(self, request: Any) -> Any:
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError


class MockBroker(PaperBroker):
    """Paper venue with scripted faults: timeouts, rejects, partial fills, duplicates."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.faults: list[str] = []
        self.order_calls = 0
        self.partial_qty = 0

    async def place_order(self, request: OrderRequest) -> Order:
        self.order_calls += 1
        fault = self.faults.pop(0) if self.faults else ""
        if fault == "timeout_before_fill":
            raise BrokerUnavailableError("submit timeout (no order)")
        if fault == "timeout_after_fill":
            await super().place_order(request)
            raise BrokerUnavailableError("submit timeout (order exists)")
        if fault == "reject":
            raise OrderRejectedError("rejected by venue")
        if fault == "partial" and self.partial_qty > 0:
            return self._place_partial(request, self.partial_qty)
        return await super().place_order(request)

    def _place_partial(self, request: OrderRequest, part: int) -> Order:
        now = self._clock.now()
        order = Order(order_id=str(uuid.uuid4()), client_order_id=request.client_order_id, symbol=request.symbol,
                      side=request.side, order_type=request.order_type, quantity=request.quantity,
                      status=OrderStatus.NEW, created_at=now, updated_at=now)
        self._store.upsert_order(order)
        price = self._prices.get(request.symbol, Decimal("2100"))
        self._apply_fill(replace(order, quantity=part), price, now)
        partial = replace(order, status=OrderStatus.PARTIALLY_FILLED, filled_quantity=Decimal(part), updated_at=now)
        self._store.upsert_order(partial)
        return partial

    def complete(self, broker_order_id: str) -> None:
        order = self._store.get_order(broker_order_id)
        assert order is not None
        remaining = int(order.quantity) - int(order.filled_quantity)
        if remaining <= 0:
            return
        now = self._clock.now()
        price = self._prices.get(order.symbol, Decimal("2100"))
        self._apply_fill(replace(order, quantity=remaining), price, now)
        self._store.upsert_order(replace(order, status=OrderStatus.FILLED,
                                        filled_quantity=Decimal(str(order.quantity)), updated_at=now))


class Env:
    INSTRUMENT = _instrument()

    def __init__(self, tmp_path: Path, *, signal: tuple[float, float] = (80.0, 0.0),
                 m15: tuple[float, float] = (80.0, 0.0), go: Decimal | None = Decimal("20000")) -> None:
        self.cfg = load_config(CONFIG)
        self.now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
        self.clock = FakeClock(self.now)
        self.store = StateStore(tmp_path / "state.sqlite")
        self.inst = _instrument(go)
        Env.INSTRUMENT = self.inst
        candles = _candles(self.now - timedelta(minutes=5 * 130), 130)
        self.price = Decimal(str(candles[-1].close))
        self.market = Market(candles, self.price)
        self.broker = MockBroker(self.store, self.clock, {"IMOEXF": self.inst}, market_data=self.market,
                                 slippage_ticks=0)
        self.broker.set_price("IMOEXF", self.price)
        self.state_path = tmp_path / "live_state.json"
        self.signal = list(signal)
        self.m15 = list(m15)
        self.tmp = tmp_path

    def loop(self, **kwargs: Any) -> LiveLoop:
        mode = kwargs.pop("mode", "SANDBOX")
        control_path = kwargs.pop("control_path", None)
        env_arg = kwargs.pop("env", None)
        settings = LiveSettings(mode=mode, starting_equity=Decimal("400000"),
                                cooldown_minutes=kwargs.pop("cooldown_minutes", 0), **kwargs)
        return LiveLoop(cfg=self.cfg, broker=self.broker, store=self.store, clock=self.clock, settings=settings,
                        signal_fn=lambda _df: SignalSnapshot(self.signal[0], self.signal[1], Decimal("2.0")),
                        m15_score_fn=lambda _df: (self.m15[0], self.m15[1]), state_path=self.state_path,
                        control_path=control_path, env=env_arg)

    def close(self) -> None:
        self.store.close()


# --------------------------------------------------------------------------- order state machine (unit)

def _tracker(qty: int = 10) -> OrderTracker:
    return OrderTracker(client_order_id="cid-1", purpose="ENTRY", side="LONG", qty=qty,
                        created_at=datetime(2026, 12, 29, 12, 0, tzinfo=UTC))


def test_ack_is_not_a_fill_and_transitions_are_validated() -> None:
    t = _tracker()
    assert str(t.state) == "CREATED"
    t.mark_submitting(datetime(2026, 12, 29, 12, 0, tzinfo=UTC))
    assert str(t.state) == "SUBMITTING"
    t.on_ack("b-1", datetime(2026, 12, 29, 12, 0, 1, tzinfo=UTC))
    assert str(t.state) == "ACKNOWLEDGED"
    assert t.filled_qty == 0 and t.remaining == 10  # ack is NOT a fill
    with pytest.raises(OrderStateError):
        t._set(OrderState.CREATED)  # backward transition is illegal


def test_duplicate_and_partial_fills() -> None:
    t = _tracker(10)
    ts = datetime(2026, 12, 29, 12, 1, tzinfo=UTC)
    t.mark_submitting(ts)
    t.on_ack("b-1", ts)
    assert t.on_fill("f-1", 4, ts) is True
    assert str(t.state) == "PARTIALLY_FILLED" and t.filled_qty == 4
    assert t.on_fill("f-1", 4, ts) is False  # duplicate fill_id ignored
    assert t.filled_qty == 4
    assert t.on_fill("f-2", 6, ts) is True
    assert str(t.state) == "FILLED" and t.remaining == 0
    assert t.on_fill("f-3", 1, ts) is False  # fill after terminal state is refused and logged
    assert t.anomalies


def test_fill_during_cancel_and_out_of_order_messages() -> None:
    ts = datetime(2026, 12, 29, 12, 1, tzinfo=UTC)
    t = _tracker(10)
    t.mark_submitting(ts)
    t.on_ack("b-1", ts)
    t.on_fill("f-1", 3, ts)
    t.request_cancel()
    assert str(t.state) == "CANCEL_PENDING"
    assert t.on_fill("f-2", 7, ts) is True  # fill that raced with the cancel request
    assert str(t.state) == "FILLED"
    assert t.on_cancel_ack(ts) is OrderState.FILLED  # late cancel ack does not undo the fill

    late = _tracker(5)
    late.mark_submitting(ts)
    assert late.on_fill("x-1", 2, ts) is True  # fill arrives BEFORE the acknowledgement
    late.on_ack("b-2", ts)
    assert str(late.state) == "PARTIALLY_FILLED" and late.broker_order_id == "b-2"


def test_illegal_transition_and_serialization_roundtrip() -> None:
    t = _tracker(5)
    with pytest.raises(OrderStateError):
        t._set(OrderState.FILLED)  # CREATED -> FILLED is not allowed
    ts = datetime(2026, 12, 29, 12, 1, tzinfo=UTC)
    t.mark_submitting(ts)
    t.on_ack("b-9", ts)
    t.on_fill("f-9", 2, ts)
    again = OrderTracker.from_dict(t.to_dict())
    assert again.state is t.state and again.filled_qty == 2 and again.broker_order_id == "b-9"
    assert list(again.processed_fills) == ["f-9"]


# --------------------------------------------------------------------------- live loop

@pytest.mark.asyncio
async def test_live_shadow_sends_no_orders(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop(mode="LIVE_SHADOW")
    r = await loop.run_once()
    assert r["action"] == "shadow_signal" and r["side"] == "LONG"
    assert env.broker.order_calls == 0
    assert env.store.list_orders() == []
    assert loop.ledger.qty == 0 and loop.fills == []
    env.close()


@pytest.mark.asyncio
async def test_sandbox_entry_add_exit_goes_through_core_and_protective_lifecycle(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    assert r1["action"] == "opened" and r1["side"] == "LONG"
    st = loop._state
    assert st["protective"]["state"] == "ACTIVE" and int(st["protective"]["qty"]) == int(r1["qty"])
    assert loop.snapshot()["psm"] == "POSITION_50"
    # add: price in profit + M15 confirmation
    up = env.price + Decimal("10")
    env.market.push_bar(up)
    env.broker.set_price("IMOEXF", up)
    env.clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] == "added"
    assert int(st["protective"]["qty"]) == int(r1["target"])
    assert loop.snapshot()["psm"] == "POSITION_100"
    # fees: ledger == broker fills
    fees_broker = sum((f.commission for f in env.store.list_fills()), Decimal("0"))
    assert loop.ledger.fees == fees_broker
    # stop exit (tick stop): price below stop
    stop = Decimal(st["stop"])
    env.broker.set_price("IMOEXF", stop - Decimal("5"))
    env.clock.advance(60)
    r3 = await loop.run_once()
    assert r3["action"] == "exit_stop"
    assert loop.ledger.qty == 0 and loop.snapshot()["psm"] == "FLAT"
    assert st["protective"]["state"] == "CANCELLED"
    env.close()


@pytest.mark.asyncio
async def test_submit_timeout_never_resubmits_and_resolves_after_two_sync_misses(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("timeout_before_fill")
    r1 = await loop.run_once()
    assert r1["action"] == "order_unresolved"
    assert env.broker.order_calls == 1
    r2 = await loop.run_once()
    assert r2["action"] == "order_unresolved"  # second miss still blocked
    r3 = await loop.run_once()
    assert r3["action"] == "opened"  # resolved as not-found after 2 broker round-trips
    assert env.broker.order_calls == 2  # the unresolved submit was NEVER retried
    assert len(env.store.list_orders()) == 1
    env.close()


@pytest.mark.asyncio
async def test_timeout_after_fill_recovers_the_fill_by_sync(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("timeout_after_fill")
    r1 = await loop.run_once()
    assert r1["action"] == "order_unresolved"
    assert env.broker.order_calls == 1
    r2 = await loop.run_once()
    assert r2["action"] in ("hold", "added")
    assert loop.ledger.qty != 0  # the venue fill was recovered exactly once
    assert env.broker.order_calls == 1  # no resubmission
    env.close()


@pytest.mark.asyncio
async def test_rejected_order_returns_to_flat_without_position(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("reject")
    r1 = await loop.run_once()
    assert loop.ledger.qty == 0 and loop.snapshot()["psm"] == "FLAT"
    assert env.broker.order_calls == 1
    r2 = await loop.run_once()
    assert r2["action"] == "opened" and loop.ledger.qty != 0
    assert r1["action"] in ("no_signal", "opened", "cooldown", "hold")
    env.close()


@pytest.mark.asyncio
async def test_partial_fill_then_complete_updates_position_and_protective(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("partial")
    env.broker.partial_qty = 2
    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    tracker = list(loop.trackers.values())[0]
    assert str(tracker.state) == "PARTIALLY_FILLED" and tracker.filled_qty == 2
    assert loop.snapshot()["psm"] == "ENTRY_PENDING"
    assert loop._state["protective"]["state"] == "ACTIVE" and int(loop._state["protective"]["qty"]) == 2
    env.broker.complete(tracker.broker_order_id)
    r2 = await loop.run_once()
    assert r2["action"] in ("hold", "added")
    assert loop.ledger.qty == int(tracker.qty) and loop.snapshot()["psm"] == "POSITION_50"
    assert loop._state["protective"]["state"] == "ACTIVE"
    env.close()


@pytest.mark.asyncio
async def test_cancel_after_partial_fill_keeps_the_filled_part(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("partial")
    env.broker.partial_qty = 3
    await loop.run_once()
    tracker = list(loop.trackers.values())[0]
    # the mock venue cannot cancel an already partially filled order: the request is refused, state reverts
    res = await loop._adapter.cancel(tracker, env.clock.now())
    assert res.error == "cancel_refused" and str(tracker.state) == "PARTIALLY_FILLED"
    # broker confirms the cancellation instead: the filled part must stay, PSM must be repaired
    tracker.request_cancel()
    tracker.on_cancel_ack(env.clock.now())
    await loop.run_once()
    assert loop.snapshot()["psm"] in ("POSITION_50", "POSITION_100")
    assert loop.ledger.qty == 3
    env.close()


@pytest.mark.asyncio
async def test_restart_after_unknown_submit_resolves_without_new_order(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.broker.faults.append("timeout_before_fill")
    await loop.run_once()
    assert env.broker.order_calls == 1
    first_cid = list(loop.trackers.values())[0].client_order_id
    loop2 = env.loop()
    await loop2.run_once()
    await loop2.run_once()
    await loop2.run_once()
    cids = [o.client_order_id for o in env.store.list_orders()]
    assert first_cid not in cids  # the unknown submission never reached the venue and was not resubmitted
    assert len(loop2.trackers) >= 1
    assert any(str(t.state) == "REJECTED" for t in loop2.trackers.values())
    env.close()


@pytest.mark.asyncio
async def test_restart_after_fill_before_ledger_save_requires_reconcile(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()  # broker filled, ledger persisted
    state = json.loads(env.state_path.read_text(encoding="utf-8"))
    state["ledger"] = {**state["ledger"], "qty": 0, "avg_price": "0", "realized": "0", "fees": "0"}
    state["psm"] = {"state": "FLAT", "adds_done": 0, "target_qty": 0, "filled_qty": 0, "resume_state": "FLAT"}
    env.state_path.write_text(json.dumps(state), encoding="utf-8")
    loop2 = env.loop()
    r = await loop2.run_once()
    assert r["action"] == "reconcile_required"
    assert env.broker.order_calls == 1  # no new order while inconsistent
    rec = await loop2.reconcile()
    assert rec["broker_qty"] == rec["ledger_qty"] != 0
    r2 = await loop2.run_once()
    assert r2["action"] in ("hold", "added")
    env.close()


@pytest.mark.asyncio
async def test_broker_discrepancy_blocks_new_risk(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()
    env.store.upsert_position(replace(_position_row(env), quantity=Decimal("999")))
    loop2 = env.loop()
    r = await loop2.run_once()
    assert r["action"] == "reconcile_required"
    assert env.broker.order_calls == 1
    env.close()


def _position_row(env: Env) -> Any:
    rows = [p for p in env.store.list_positions() if p.symbol == "IMOEXF"]
    assert rows, "expected an open position"
    return rows[0]


@pytest.mark.asyncio
async def test_unknown_go_blocks_entry_and_known_go_allows(tmp_path: Path) -> None:
    env = Env(tmp_path / "nogo", go=None)
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "blocked" and r["reason"] == "go_unknown"
    assert env.broker.order_calls == 0
    env.close()

    env2 = Env(tmp_path / "go")
    loop2 = env2.loop()
    r2 = await loop2.run_once()
    assert r2["action"] == "opened" and env2.broker.order_calls == 1
    env2.close()


@pytest.mark.asyncio
async def test_stale_market_data_blocks_new_risk(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.clock.advance(1800)  # 30 minutes after the last closed bar
    r = await loop.run_once()
    assert r["action"] == "stale_data"
    assert env.broker.order_calls == 0
    env.close()


@pytest.mark.asyncio
async def test_broker_unavailable_returns_error_without_orders(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.market.fail = True
    r = await loop.run_once()
    assert r["action"] == "broker_unavailable"
    assert env.broker.order_calls == 0
    env.close()


@pytest.mark.asyncio
async def test_emergency_close_and_kill_switch(tmp_path: Path) -> None:
    env = Env(tmp_path)
    control = env.tmp / "control.json"
    env.state_path = env.tmp / "live_state.json"
    loop = env.loop(control_path=control)
    await loop.run_once()
    from hats.app import ControlFile, ControlState

    ControlFile(control).write(ControlState(state="RUN", emergency_close=True))
    r = await loop.run_once()
    assert r["action"] == "emergency_exit"
    assert loop.ledger.qty == 0
    loop._kill.trip("test")
    r2 = await loop.run_once()
    assert r2["action"] == "paused"
    env.close()


@pytest.mark.asyncio
async def test_position_carried_across_trading_day(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    qty = loop.ledger.qty
    env.now = env.now + timedelta(days=1)
    env.clock.set(env.now)
    loop2 = env.loop(max_data_age_min=2000.0)  # overnight gap: the stale-data gate is covered separately
    r2 = await loop2.run_once()
    assert r2["action"] in ("hold", "added")
    assert loop2.ledger.qty == qty
    env.close()


@pytest.mark.asyncio
async def test_duplicate_messages_do_not_double_apply(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()
    fill = loop.fills[0]
    before = (loop.ledger.qty, loop.ledger.fees, loop.ledger.realized)
    for _ in range(3):
        loop.ledger.apply_fill(fill)  # repeated delivery of the same FillEvent
    assert (loop.ledger.qty, loop.ledger.fees, loop.ledger.realized) == before
    # a duplicated broker fill message (same fill_id) also stays a no-op
    await loop.run_once()
    assert (loop.ledger.qty, loop.ledger.fees, loop.ledger.realized) == before
    env.close()


@pytest.mark.asyncio
async def test_exit_quantity_guard_prevents_flip(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()
    from hats.core.trading_core import Decision

    with pytest.raises(RuntimeError):
        loop._assert_no_flip(Decision(Action.EXIT, side="LONG", qty=abs(int(loop.ledger.qty)) + 5))
    env.close()


@pytest.mark.asyncio
async def test_mode_validation_is_fail_closed(tmp_path: Path) -> None:
    env = Env(tmp_path)
    with pytest.raises(ValueError):
        env.loop(mode="YOLO")
    with pytest.raises(LiveTradingDisabled):
        env.loop(mode="LIVE")  # LIVE without the env gate is refused
    env.close()


@pytest.mark.asyncio
async def test_live_mode_requires_env_gate(tmp_path: Path) -> None:
    env = Env(tmp_path)
    cfg = env.cfg
    settings = LiveSettings(mode="LIVE", starting_equity=Decimal("400000"))
    with pytest.raises(LiveTradingDisabled):
        LiveLoop(cfg=cfg, broker=env.broker, clock=env.clock, settings=settings, store=env.store,
                 state_path=env.state_path, env={})
    loop = LiveLoop(cfg=cfg, broker=env.broker, clock=env.clock, settings=settings, store=env.store,
                    state_path=env.state_path, env={"HATS_LIVE_CONFIRM": "YES"})
    assert loop.snapshot()["qty"] == "0"
    env.close()

"""Phase 6A.2 integration tests: PaperLoop on the Unified Trading Core."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from hats.app import ControlFile, ControlState, LoopSettings, PaperLoop, SignalSnapshot
from hats.broker.base import Broker, BrokerUnavailableError
from hats.broker.paper import PaperBroker
from hats.core.clock import FakeClock
from hats.core.config import load_config
from hats.core.models import Candle, Instrument, Timeframe
from hats.core.trading_core import (
    Action,
    CoreConfig,
    FillEvent,
    PortfolioLedger,
    PositionState,
    PositionStateMachine,
)
from hats.storage.store import StateStore

CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.yaml"
INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"))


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

    def push_gap_bar(self, op: Decimal, close: Decimal) -> None:
        last = self._candles[-1]
        self._candles.append(Candle("IMOEXF", Timeframe.M5, last.open_time + timedelta(minutes=5), op,
                                    max(op, close), min(op, close), close, Decimal("1000"),
                                    Decimal("600"), Decimal("400")))
        self._price = close

    async def get_instrument(self, symbol: str) -> Instrument:
        return INSTRUMENT

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        if self.fail:
            raise BrokerUnavailableError("connection lost")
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


class Env:
    def __init__(self, tmp_path: Path, *, signal: tuple[float, float] = (80.0, 0.0),
                 m15: tuple[float, float] = (80.0, 0.0), symbols: dict[str, Instrument] | None = None) -> None:
        self.cfg = load_config(CONFIG)
        self.now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
        self.clock = FakeClock(self.now)
        self.store = StateStore(tmp_path / "state.sqlite")
        candles = _candles(self.now - timedelta(minutes=5 * 120), 130)
        self.price = Decimal(str(candles[-1].close))
        self.market = Market(candles, self.price)
        self.broker = PaperBroker(self.store, self.clock, symbols or {"IMOEXF": INSTRUMENT},
                                  market_data=self.market, slippage_ticks=0)
        self.broker.set_price("IMOEXF", self.price)
        self.state_path = tmp_path / "loop_state.json"
        self.signal = list(signal)
        self.m15 = list(m15)
        self.tmp = tmp_path

    def loop(self, **kwargs: object) -> PaperLoop:
        settings = LoopSettings(starting_equity=Decimal("400000"), **kwargs)  # type: ignore[arg-type]
        return PaperLoop(cfg=self.cfg, broker=self.broker, store=self.store, clock=self.clock, settings=settings,
                         signal_fn=lambda _df: SignalSnapshot(self.signal[0], self.signal[1], Decimal("2.0")),
                         m15_score_fn=lambda _df: (self.m15[0], self.m15[1]),
                         state_path=self.state_path)

    def close(self) -> None:
        self.store.close()


def _seed_state(path: Path, **kw: object) -> None:
    realized = Decimal(str(kw.get("realized", "0")))
    equity = Decimal("400000") + realized
    state = {
        "schema": 2,
        "ledger": {"qty": int(str(kw.get("qty", 0))), "avg_price": str(kw.get("avg", "0")),
                   "realized": str(realized), "fees": "0", "funding": "0",
                   "starting_equity": "400000", "processed": []},
        "psm": {"state": str(kw.get("psm", "FLAT")), "adds_done": 0, "target_qty": int(str(kw.get("target", 0))),
                "filled_qty": 0, "resume_state": "FLAT"},
        "stop": kw.get("stop"), "side": str(kw.get("side", "")), "opened_at": None, "last_exit": None,
        "day": str(kw.get("day", "2026-12-29")), "week": str(kw.get("week", "2026-52")),
        "day_start_equity": str(kw.get("day_start", equity)),
        "week_start_equity": str(kw.get("week_start", equity)),
        "peak_equity": str(kw.get("peak", equity)),
        "reconcile_required": False, "cycles": 0,
    }
    path.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.asyncio
async def test_loop_uses_unified_core_and_ledger_is_the_only_money_state(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "opened" and r["side"] == "LONG"
    assert isinstance(loop.ledger, PortfolioLedger)
    snap = loop.snapshot()
    assert snap["psm"] == PositionState.POSITION_50.value
    assert int(snap["qty"]) == int(r["qty"]) == int(r["target"]) // 2  # first entry = 50%
    assert len(loop.fills) == 1 and loop.fills[0].action is Action.ENTER
    # ledger money == broker commissions, position == broker position
    pos = [p for p in await env.broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert int(pos.quantity) == loop.ledger.qty
    fees_broker = sum((f.commission for f in env.store.list_fills()), Decimal("0"))
    assert loop.ledger.fees == fees_broker
    # idempotent fill: re-applying the same FillEvent changes nothing
    fill = loop.fills[0]
    before = (loop.ledger.qty, loop.ledger.fees, loop.ledger.realized)
    loop.ledger.apply_fill(fill)
    assert (loop.ledger.qty, loop.ledger.fees, loop.ledger.realized) == before
    env.close()


@pytest.mark.asyncio
async def test_second_entry_moves_state_machine_to_position_100(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    up = env.price + Decimal("10")
    env.market.push_bar(up)
    env.broker.set_price("IMOEXF", up)
    env.clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] == "added"
    assert loop.snapshot()["psm"] == PositionState.POSITION_100.value
    assert int(loop.snapshot()["qty"]) == int(r1["target"])
    assert len(loop.fills) == 2
    env.close()


@pytest.mark.asyncio
async def test_duplicate_cycle_does_not_reenter(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    assert r1["action"] == "opened"
    r2 = await loop.run_once()  # same clock / same closed bar
    assert r2["action"] == "hold"
    assert len(loop.fills) == 1
    env.close()


@pytest.mark.asyncio
async def test_restart_with_open_position_restores_ledger_and_stop(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    assert (await loop.run_once())["action"] == "opened"
    stop_before = loop.snapshot()["stop"]
    loop2 = env.loop()  # same state file + same broker (restart)
    assert loop2.snapshot()["qty"] == loop.snapshot()["qty"]
    assert loop2.snapshot()["psm"] == PositionState.POSITION_50.value
    assert loop2.snapshot()["stop"] == stop_before
    env.clock.advance(300)
    r2 = await loop2.run_once()
    assert r2["action"] == "hold"
    assert len(loop2.fills) == 0  # no duplicate entry after restart
    env.close()


@pytest.mark.asyncio
async def test_reconcile_blocks_new_orders_until_manual_reconcile(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()  # opens a position at the broker
    # corrupt the persisted ledger: the state file claims FLAT while the venue holds a position
    _seed_state(env.state_path, qty=0, psm="FLAT")
    loop2 = env.loop()
    r = await loop2.run_once()
    assert r["action"] == "reconcile_required"
    assert len(loop2.fills) == 0
    rec = await loop2.reconcile()
    assert rec["action"] == "reconciled" and rec["ledger_qty"] == rec["broker_qty"] != 0
    r2 = await loop2.run_once()
    assert r2["action"] in ("hold", "added")
    env.close()


@pytest.mark.asyncio
async def test_connection_loss_trips_kill_switch_and_blocks(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    env.market.fail = True
    await loop.run_forever(iterations=1)
    assert loop._kill.tripped
    env.market.fail = False
    r = await loop.run_once()
    assert r["action"] == "paused"
    assert len(loop.fills) == 0
    loop._kill.reset()
    r2 = await loop.run_once()
    assert r2["action"] == "opened"
    env.close()


@pytest.mark.asyncio
async def test_daily_loss_limit_blocks_and_resets_next_day(tmp_path: Path) -> None:
    env = Env(tmp_path)
    _seed_state(env.state_path, realized="-9000", day="2026-12-29", week="2026-52",
                peak="400000", day_start="400000", week_start="400000")
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "blocked" and "RESTRICTED" in r["reason"]
    # a new trading day resets the day anchor -> risk state returns to NORMAL
    _seed_state(env.state_path, realized="-9000", day="2026-12-28", week="2026-52",
                peak="400000", day_start="400000", week_start="400000")
    loop2 = env.loop()
    r2 = await loop2.run_once()
    assert r2["action"] == "opened"
    env.close()


@pytest.mark.asyncio
async def test_weekly_loss_limit_halts(tmp_path: Path) -> None:
    env = Env(tmp_path)
    iso = env.now.isocalendar()
    week = f"{iso[0]}-{iso[1]:02d}"
    _seed_state(env.state_path, realized="-21000", day="2026-12-29", week=week,
                peak="400000", day_start="400000", week_start="400000")
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "blocked" and "HALT" in r["reason"]
    env.close()


@pytest.mark.asyncio
async def test_restricted_is_absorbing_while_flat(tmp_path: Path) -> None:
    """Audit of the current policy: drawdown >= 5% keeps the loop RESTRICTED across days, weeks and restarts."""
    env = Env(tmp_path)
    # peak 400000, equity 378000 (realized -22000) -> drawdown 5.5% >= max_dd/2 -> RESTRICTED
    _seed_state(env.state_path, realized="-22000", peak="400000", day="2026-12-29", week="2026-52")
    loop = env.loop()
    r1 = await loop.run_once()
    assert r1["action"] == "blocked" and "RESTRICTED" in r1["reason"]
    # next day: day anchor resets, the drawdown does not
    _seed_state(env.state_path, realized="-22000", peak="400000", day="2000-01-01", week="2000-01")
    loop2 = env.loop()
    r2 = await loop2.run_once()
    assert r2["action"] == "blocked" and "RESTRICTED" in r2["reason"]
    # restart keeps the peak in the state file -> still blocked
    loop3 = env.loop()
    r3 = await loop3.run_once()
    assert r3["action"] == "blocked"
    env.close()


@pytest.mark.asyncio
async def test_gap_through_stop_fills_at_open(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    stop = Decimal(str(r1["stop"]))
    env.market.push_gap_bar(op=stop - Decimal("30"), close=stop - Decimal("35"))
    env.broker.set_price("IMOEXF", stop - Decimal("30"))
    env.clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] == "exit_stop" and r2["reason"] == "gap"
    assert Decimal(str(r2["price"])) == stop - Decimal("30")
    assert loop.ledger.qty == 0
    env.close()


@pytest.mark.asyncio
async def test_margin_limit_blocks_entry(tmp_path: Path) -> None:
    big_go = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"),
                        initial_margin_buy=Decimal("250000"))
    env = Env(tmp_path, symbols={"IMOEXF": big_go})
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "size_too_small"
    assert len(loop.fills) == 0
    env.close()


@pytest.mark.asyncio
async def test_position_survives_trading_day_change(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    assert (await loop.run_once())["action"] == "opened"
    qty = loop.snapshot()["qty"]
    # jump to the next trading day with an unchanged price
    env.now = env.now + timedelta(days=1)
    env.clock.set(env.now)
    loop2 = env.loop()
    r2 = await loop2.run_once()
    assert r2["action"] == "hold"
    assert loop2.snapshot()["qty"] == qty  # position carried over, not closed
    assert loop2.snapshot()["psm"] == PositionState.POSITION_50.value
    env.close()


@pytest.mark.asyncio
async def test_partial_fills_and_cancel_in_state_machine() -> None:
    core = CoreConfig(starting_equity=Decimal("400000"))
    led = PortfolioLedger(core, starting_equity=Decimal("400000"))
    sm = PositionStateMachine()
    ts = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    from hats.core.trading_core import Decision
    dec = Decision(Action.ENTER, side="LONG", qty=10, stop_price=Decimal("2090"), target_qty=20)
    sm.on_decision(dec)
    assert sm.state is PositionState.ENTRY_PENDING
    # partial fill: 4 of 10 -> still pending
    f1 = FillEvent(ts, "LONG", Action.ENTER, 4, Decimal("2100"), Decimal("21"), "PARTIAL", "p1")
    led.apply_fill(f1)
    sm.on_fill(f1, led)
    assert sm.state is PositionState.ENTRY_PENDING
    # remaining 6 -> POSITION_50
    f2 = FillEvent(ts, "LONG", Action.ENTER, 6, Decimal("2100"), Decimal("31.50"), "FULL", "p2")
    led.apply_fill(f2)
    sm.on_fill(f2, led)
    assert str(sm.state) == "POSITION_50" and led.qty == 10
    # cancel of a pending add restores the previous state
    sm.on_decision(Decision(Action.ADD, side="LONG", qty=10))
    assert str(sm.state) == "ADD_PENDING"
    assert sm.on_cancel() is PositionState.POSITION_50


@pytest.mark.asyncio
async def test_no_lookahead_future_bars_do_not_change_previous_decisions(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r1 = await loop.run_once()
    first_fill = loop.fills[0]
    # append a wild future bar: the decision already made must not change
    env.market.push_bar(env.price + Decimal("200"))
    env.clock.advance(300)
    r2 = await loop.run_once()
    assert r2["action"] in ("hold", "added", "exit_stop", "exit_opposite")
    assert loop.fills[0] == first_fill
    assert r1["action"] == "opened"
    env.close()


@pytest.mark.asyncio
async def test_determinism_two_identical_runs(tmp_path: Path) -> None:
    results = []
    for k in range(2):
        env = Env(tmp_path / f"run{k}")
        (tmp_path / f"run{k}").mkdir(exist_ok=True)
        loop = env.loop()
        actions = []
        for _ in range(6):
            actions.append((await loop.run_once())["action"])
            env.market.push_bar(env.price + Decimal("3"))
            env.broker.set_price("IMOEXF", env.price + Decimal("3"))
            env.clock.advance(300)
        results.append((actions, [(f.action.value, f.qty, str(f.price)) for f in loop.fills]))
        env.close()
    assert results[0] == results[1]


@pytest.mark.asyncio
async def test_control_emergency_close_goes_through_core(tmp_path: Path) -> None:
    env = Env(tmp_path)
    control = ControlFile(tmp_path / "control.json")
    env.state_path = tmp_path / "loop_state.json"
    loop = PaperLoop(cfg=env.cfg, broker=env.broker, store=env.store, clock=env.clock,
                     settings=LoopSettings(starting_equity=Decimal("400000")),
                     signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                     m15_score_fn=lambda _df: (80.0, 0.0), state_path=env.state_path,
                     control_path=tmp_path / "control.json")
    await loop.run_once()
    control.write(ControlState(state="RUN", emergency_close=True))
    r = await loop.run_once()
    assert r["action"] == "emergency_exit"
    assert loop.snapshot()["psm"] == PositionState.FLAT.value and loop.ledger.qty == 0
    env.close()


@pytest.mark.asyncio
async def test_fees_and_money_are_identical_across_restart_and_repeated_fill(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    assert (await loop.run_once())["action"] == "opened"
    fees_after_entry = loop.ledger.fees
    # broker fills are retrievable repeatedly (same order -> same fill), ledger is idempotent by fill_id
    orders = env.store.list_orders()
    first_order = orders[0]
    f1 = env.store.fills_for_order(first_order.order_id)
    f2 = env.store.fills_for_order(first_order.order_id)
    assert len(f1) == len(f2) == 1 and f1[0].fill_id == f2[0].fill_id
    ledger_fill = loop.fills[0]
    loop.ledger.apply_fill(ledger_fill)  # replay of the same FillEvent must be a no-op
    assert loop.ledger.fees == fees_after_entry
    # restart: ledger restored from JSON == broker money
    loop2 = env.loop()
    assert loop2.ledger.fees == loop.ledger.fees
    assert loop2.ledger.qty == loop.ledger.qty
    assert loop2.ledger.realized == loop.ledger.realized
    fees_broker = sum((f.commission for f in env.store.list_fills()), Decimal("0"))
    assert loop2.ledger.fees == fees_broker
    env.close()


@pytest.mark.asyncio
async def test_restart_between_fill_and_state_save_is_blocked(tmp_path: Path) -> None:
    """Crash window: the broker fill exists, the ledger was not persisted -> no new orders until reconcile."""
    env = Env(tmp_path)
    loop = env.loop()
    await loop.run_once()
    persisted = json.loads(env.state_path.read_text(encoding="utf-8"))
    ledger_before = dict(persisted["ledger"])  # snapshot of the persisted ledger
    # simulate a crash right after the broker fill, before _persist(): rewind the ledger part of the state file
    empty = json.loads(json.dumps(persisted))
    empty["ledger"] = {**ledger_before, "qty": 0, "avg_price": "0", "realized": "0", "fees": "0"}
    empty["psm"] = {"state": "FLAT", "adds_done": 0, "target_qty": 0, "filled_qty": 0, "resume_state": "FLAT"}
    env.state_path.write_text(json.dumps(empty), encoding="utf-8")
    loop2 = env.loop()
    r = await loop2.run_once()
    assert r["action"] == "reconcile_required"
    assert len(loop2.fills) == 0
    rec = await loop2.reconcile()
    assert rec["broker_qty"] == rec["ledger_qty"] != 0
    env.close()


@pytest.mark.asyncio
async def test_margin_absent_value_allows_entry_and_present_value_caps_margin(tmp_path: Path) -> None:
    env = Env(tmp_path)
    loop = env.loop()
    r = await loop.run_once()
    assert r["action"] == "opened"
    snap = loop.snapshot(env.price)
    assert snap["used_margin"] == "0" and snap["free_margin"] == snap["equity"]  # GO absent -> no margin usage
    env.close()

    # with ГО present: used margin = |qty| * GO, free margin = equity - used, entry still allowed for small GO
    inst = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                      min_price_increment=Decimal("0.5"), point_value=Decimal("10"),
                      initial_margin_buy=Decimal("20000"))
    env2 = Env(tmp_path / "go", symbols={"IMOEXF": inst})
    (tmp_path / "go").mkdir(exist_ok=True)
    loop2 = env2.loop()
    r2 = await loop2.run_once()
    assert r2["action"] == "opened"
    snap2 = loop2.snapshot(env2.price)
    used = Decimal(snap2["used_margin"])
    assert used == Decimal(abs(int(snap2["qty"]))) * Decimal("20000")
    assert Decimal(snap2["free_margin"]) == Decimal(snap2["equity"]) - used
    env2.close()


@pytest.mark.asyncio
async def test_legacy_add_gates_are_not_silently_ignored(tmp_path: Path) -> None:
    # gate disabled (None) -> add happens on the M15 confirmation
    env = Env(tmp_path / "a")
    (tmp_path / "a").mkdir(exist_ok=True)
    loop = env.loop()
    assert (await loop.run_once())["action"] == "opened"
    up = env.price + Decimal("10")
    env.market.push_bar(up)
    env.broker.set_price("IMOEXF", up)
    env.clock.advance(300)
    assert (await loop.run_once())["action"] == "added"
    env.close()

    # add_confirm_timeout_min = 1 -> after 10 minutes the add is refused (no silent ignoring)
    env2 = Env(tmp_path / "b")
    (tmp_path / "b").mkdir(exist_ok=True)
    loop2 = env2.loop(add_confirm_timeout_min=1)
    assert (await loop2.run_once())["action"] == "opened"
    up2 = env2.price + Decimal("10")
    env2.market.push_bar(up2)
    env2.broker.set_price("IMOEXF", up2)
    env2.clock.advance(600)
    r = await loop2.run_once()
    assert r["action"] == "hold" and loop2.snapshot()["psm"] == PositionState.POSITION_50.value
    env2.close()

    # add_max_distance_atr = 0.01 -> price far from the average blocks the add
    env3 = Env(tmp_path / "c")
    (tmp_path / "c").mkdir(exist_ok=True)
    loop3 = env3.loop(add_max_distance_atr=0.01)
    assert (await loop3.run_once())["action"] == "opened"
    up3 = env3.price + Decimal("10")
    env3.market.push_bar(up3)
    env3.broker.set_price("IMOEXF", up3)
    env3.clock.advance(300)
    r3 = await loop3.run_once()
    assert r3["action"] == "hold" and loop3.snapshot()["psm"] == PositionState.POSITION_50.value
    env3.close()


def test_backtest_fee_total_matches_fills_and_trades() -> None:
    import pandas as pd

    from hats.backtesting.engine import BacktestConfig, run_backtest

    closes = [2000.0 + 8.0 * (k + 1) for k in range(30)]
    prev = closes[0]
    rows = []
    for c in closes:
        rows.append((prev, max(prev, c) + 1.0, min(prev, c) - 1.0, c))
        prev = c
    idx = pd.DatetimeIndex(pd.date_range("2026-01-05 07:00", periods=30, freq="5min", tz="UTC"))
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)
    atr = pd.Series(2.0, index=idx)
    long_s = pd.Series(0.0, index=idx)
    long_s.iloc[10] = 80.0
    short_s = pd.Series(0.0, index=idx)
    res = run_backtest(df, long_s, short_s, atr, BacktestConfig())
    assert res.fees_total == sum((f.fee for f in res.fills), Decimal("0"))
    assert res.fees_total == sum((t.fees for t in res.trades), Decimal("0"))
    assert res.fees_total == sum((t.fees for t in res.trades if t.reason == "end_of_data"), Decimal("0")) +         sum((t.fees for t in res.trades if t.reason != "end_of_data"), Decimal("0"))
    # every closed cycle's pnl is net of its own fees; the last (end_of_data) trade makes the sums equal
    assert res.final_equity == res.starting_equity + sum((t.pnl for t in res.trades), Decimal("0"))

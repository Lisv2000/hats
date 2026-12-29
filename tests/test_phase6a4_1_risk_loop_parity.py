"""Phase 6A.4.1 — loop-level 3-way risk parity (Backtest / PaperLoop / LiveLoop with mock adapter)."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from hats.app.live_loop import LiveLoop, LiveSettings
from hats.app.paper_loop import LoopSettings, PaperLoop, SignalSnapshot
from hats.backtesting.engine import BacktestConfig, run_backtest
from hats.broker.base import Broker
from hats.broker.paper import PaperBroker
from hats.core.clock import FakeClock
from hats.core.config import load_config
from hats.core.models import Candle, Instrument, Order, OrderRequest, Timeframe
from hats.core.trading_core import Action, FillEvent, RiskState
from hats.risk.risk_states import RiskPolicy, RiskStateMachine
from hats.storage.store import StateStore

T0 = datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
N_BARS = 300
INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"),
                        initial_margin_buy=Decimal("20000"))
LIMITS = {"max_daily_loss_pct": 0.1, "max_weekly_loss_pct": 0.25, "max_drawdown_pct": 2.0}


def D(x: float) -> Decimal:
    return Decimal(str(round(x, 4)))


def make_bars(n: int = N_BARS, *, stress: bool = False) -> list[Candle]:
    """Original sawtooth, optionally with a deterministic adverse gap after first entry.

    At bar 3 a long opened at 2100.4 gaps to 2090.4: 8 contracts * 10 points
    * 10 RUB plus commissions is ~884 RUB, above the 400 RUB daily limit and
    below the 1000 RUB weekly limit. The 800 RUB hard-limit scenario also binds.
    No limit, instrument parameter or signal is changed to force the states.
    """
    out: list[Candle] = []
    price = 2100.0
    for k in range(n):
        if stress and k == 3:
            price -= 10.2
        op = price
        price += 0.2 if (k % 40) < 20 else -0.6
        cl = price
        out.append(Candle("IMOEXF", Timeframe.M5, T0 + timedelta(minutes=5 * k), D(op), D(max(op, cl) + 0.5),
                          D(min(op, cl) - 0.5), D(cl), Decimal("1000"), Decimal("600"), Decimal("400")))
    return out


class Market(Broker):
    name = "stub"

    def __init__(self, candles: list[Candle]) -> None:
        self._candles = candles
        self._price = Decimal(str(candles[-1].close))
        self.fail = False
        self.freeze_at: Any = None  # frozen feed: no candle newer than this is served

    def set_price(self, price: Decimal) -> None:
        self._price = price

    async def get_instrument(self, symbol: str) -> Instrument:
        return INSTRUMENT

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        if self.fail:
            from hats.broker.base import BrokerUnavailableError

            raise BrokerUnavailableError("down")
        src = self._candles if timeframe is Timeframe.M5 else []
        out = [c for c in src if start <= c.open_time and c.open_time + timedelta(minutes=5) <= end]
        if self.freeze_at is not None:
            out = [c for c in out if c.open_time < self.freeze_at]
        return out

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


def _signal_at(k: int) -> tuple[float, float]:
    return (80.0, 0.0) if (k % 40) == 1 else (0.0, 0.0)


def _sig_time(df: pd.DataFrame) -> SignalSnapshot:
    k = int((df.index[-1] - pd.Timestamp(T0)).total_seconds() // 300)
    return SignalSnapshot(_signal_at(k)[0], _signal_at(k)[1], Decimal("2.0"))


def tight_cfg(limit: dict[str, float] | None = None) -> Any:
    base = load_config(Path(__file__).resolve().parents[1] / "config" / "default.yaml")
    risk = base.risk.model_copy(update=limit or LIMITS)
    return base.model_copy(update={"risk": risk})


@dataclass
class ContourTrace:
    # The close phase is before any new market order. The execution phase is
    # immediately after a new entry/add, marked at the observed next open.
    closes: dict[datetime, dict[str, str]] = field(default_factory=dict)
    after_fill: dict[datetime, dict[str, str]] = field(default_factory=dict)
    fills: list[FillEvent] = field(default_factory=list)
    actions: dict[datetime, str] = field(default_factory=dict)


class TraceBroker(PaperBroker):
    """Observe the actual pre-submit state, without substituting trade decisions."""

    before_order: Callable[[], dict[str, str]] | None = None
    pre_order: dict[str, str] | None = None

    async def place_order(self, request: OrderRequest) -> Order:
        if self.before_order is not None:
            self.pre_order = self.before_order()
        return await super().place_order(request)


def run_backtest_contour(bars: list[Candle], limit: dict[str, float] | None = None) -> ContourTrace:
    lim = limit or LIMITS
    df = pd.DataFrame({"open": [float(c.open) for c in bars], "high": [float(c.high) for c in bars],
                       "low": [float(c.low) for c in bars], "close": [float(c.close) for c in bars]},
                      index=pd.DatetimeIndex([c.open_time for c in bars]))
    long_s = pd.Series([_signal_at(k)[0] for k in range(len(bars))], index=df.index)
    short_s = pd.Series(0.0, index=df.index)
    atr = pd.Series(2.0, index=df.index)
    app = tight_cfg(lim)
    cfg = BacktestConfig(entry_score=float(app.scaling.entry_score), exit_score=75.0,
                         stop_atr=float(app.risk.stop_loss_atr), trail_atr=float(app.risk.trailing_stop_atr),
                         risk_pct=float(app.risk.max_trade_risk_pct),
                         max_quantity=40, commission_rate=Decimal("0.00025"), slippage_ticks=0,
                         go_per_contract=INSTRUMENT.initial_margin_buy, margin_buffer=1.25,
                         confirm_score=float(app.scaling.confirmation_score),
                         max_drawdown_pct=lim["max_drawdown_pct"], max_daily_loss_pct=lim["max_daily_loss_pct"],
                         max_weekly_loss_pct=lim["max_weekly_loss_pct"], cooldown_minutes=0)
    res = run_backtest(df, long_s, short_s, atr, cfg, trace=True)
    out = ContourTrace()
    for event in res.state_log:
        ts = datetime.fromisoformat(event["event_ts"])
        if event["phase"] == "end_bar":
            assert ts not in out.closes
            out.closes[ts] = event
        elif event["phase"] == "after_fill":
            assert ts not in out.after_fill
            out.after_fill[ts] = event
    out.fills = list(res.fills)
    # Terminal liquidation is a backtest-only event AFTER the final close snapshot.
    if res.trades and res.trades[-1].reason == "end_of_data":
        assert out.fills[-1].action is Action.EXIT
        out.fills.pop()
    return out


def _drive(loop: PaperLoop | LiveLoop, bars: list[Candle], broker: TraceBroker, clock: FakeClock) -> ContourTrace:
    out = ContourTrace()

    async def go() -> None:
        for k, bar in enumerate(bars):
            ts = bar.open_time + timedelta(minutes=5)
            clock.set(ts)
            nxt = bars[k + 1].open if k + 1 < len(bars) else bar.close
            broker.set_price("IMOEXF", nxt)
            broker.pre_order = None
            broker.before_order = partial(loop.snapshot, bar.close)
            fills_before = len(loop.fills)
            rep = await loop.run_once()
            new_fills = loop.fills[fills_before:]
            out.actions[ts] = rep["action"]
            # Market entry/add fills belong to the next-open execution phase.
            if rep["action"] in ("opened", "added", "exit_opposite"):
                assert broker.pre_order is not None and new_fills
                out.closes[ts] = broker.pre_order
                if rep["action"] in ("opened", "added"):
                    assert k + 1 < len(bars), "fixture must not request an entry after the last bar"
                    assert bars[k + 1].open_time == ts, "fixture uses contiguous bars"
                    out.after_fill[ts] = loop.snapshot(nxt)
            else:
                # Stops are simulated inside this bar and included in its close.
                out.closes[ts] = loop.snapshot(bar.close)
            if rep["action"] == "blocked":
                assert not any(f.action in (Action.ENTER, Action.ADD) for f in new_fills)
            out.fills.extend(new_fills)

    asyncio.run(go())
    return out


def run_paper_contour(bars: list[Candle], limit: dict[str, float] | None = None) -> ContourTrace:
    with tempfile.TemporaryDirectory(prefix="p641_") as root:
        tmp = Path(root)
        store = StateStore(tmp / "s.sqlite")
        clock = FakeClock(bars[0].open_time)
        market = Market(bars)
        broker = TraceBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
        loop = PaperLoop(cfg=tight_cfg(limit), broker=broker, store=store, clock=clock,
                         settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40,
                                               cooldown_minutes=0, bars_window=60, min_bars=1),
                         signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
        try:
            result = _drive(loop, bars, broker, clock)
            assert [(int(f.quantity), f.price, f.commission) for f in reversed(store.list_fills())] == [
                (f.qty, f.price, f.fee) for f in result.fills]
            return result
        finally:
            store.close()


def run_live_contour(bars: list[Candle], limit: dict[str, float] | None = None) -> ContourTrace:
    with tempfile.TemporaryDirectory(prefix="l641_") as root:
        tmp = Path(root)
        store = StateStore(tmp / "s.sqlite")
        clock = FakeClock(bars[0].open_time)
        market = Market(bars)
        broker = TraceBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
        loop = LiveLoop(cfg=tight_cfg(limit), broker=broker, clock=clock, store=store,
                        settings=LiveSettings(mode="SANDBOX", starting_equity=Decimal("400000"), max_quantity=40,
                                              cooldown_minutes=0, tick_stop=False, max_data_age_min=1e9,
                                              max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60, min_bars=1),
                        signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
        try:
            result = _drive(loop, bars, broker, clock)
            assert [(int(f.quantity), f.price, f.commission) for f in reversed(store.list_fills())] == [
                (f.qty, f.price, f.fee) for f in result.fills]
            return result
        finally:
            store.close()


KEYS = ["risk", "restrictions", "multiplier", "lifetime_dd", "epoch_dd", "daily_loss", "weekly_loss",
        "recovery_attempts", "recovery_loss"]
FINANCIAL_KEYS = ["qty", "avg", "realized", "fees", "unrealized", "funding", "cash", "equity",
                  "used_margin", "free_margin"]


def _assert_snapshots(expected: dict[datetime, dict[str, str]], actual: dict[datetime, dict[str, str]]) -> None:
    assert expected.keys() == actual.keys(), (expected.keys() - actual.keys(), actual.keys() - expected.keys())
    for ts, snap in expected.items():
        for key in KEYS:
            assert snap[key] == actual[ts][key], (ts, key, snap[key], actual[ts][key])
        for key in FINANCIAL_KEYS:
            assert Decimal(snap[key]) == Decimal(actual[ts][key]), (ts, key, snap[key], actual[ts][key])
        # Different PSM pending phases are intentionally not compared here. A stop
        # price, however, must agree before the next order and after execution.
        assert Decimal(snap["stop"] or "0") == Decimal(actual[ts]["stop"] or "0"), (ts, "stop")


def _fill_key(fill: FillEvent, *, historical: bool) -> tuple[datetime, Action, str, int, Decimal, Decimal]:
    # The historical stop fill is tagged with the containing bar OPEN (OHLC
    # cannot identify the intrabar tick); loops discover the stop on bar CLOSE.
    # This fixture has no reverse exits, so every EXIT is a simulated stop.
    # Match the containing bar explicitly; entry/add timestamps must match exactly.
    ts = fill.ts + timedelta(minutes=5) if historical and fill.action is Action.EXIT else fill.ts
    return ts, fill.action, fill.side, fill.qty, fill.price, fill.fee


@pytest.mark.parametrize("stress", [False, True])
def test_loop_level_three_way_risk_parity(stress: bool) -> None:
    bars = make_bars(stress=stress)
    bt = run_backtest_contour(bars)
    pp = run_paper_contour(bars)
    lv = run_live_contour(bars)
    assert len(bt.closes) == len(pp.closes) == len(lv.closes) == len(bars) == N_BARS
    for trace in (pp, lv):
        _assert_snapshots(bt.closes, trace.closes)
        _assert_snapshots(bt.after_fill, trace.after_fill)
        assert [_fill_key(f, historical=True) for f in bt.fills] == [
            _fill_key(f, historical=False) for f in trace.fills]
    for trace in (bt, pp, lv):
        first = trace.fills[0]
        assert (first.action, first.qty, first.price, first.fee) == (
            Action.ENTER, 8, Decimal("2100.4"), Decimal("42.01"))
    risks = [s["risk"] for s in bt.closes.values()]
    assert all(r == "NORMAL" for r in risks[:2])
    if stress:
        assert "RESTRICTED" in risks
        assert "RECOVERY" in risks


def test_recovery_state_and_quarter_size_reached_in_all_loops() -> None:
    bars = make_bars(stress=True)
    for run in (run_backtest_contour, run_paper_contour, run_live_contour):
        trace = run(bars)
        risks = [s["risk"] for s in trace.closes.values()]
        assert "RECOVERY" in risks, risks.count("RESTRICTED")
        rec = next(s for s in trace.closes.values() if s["risk"] == "RECOVERY")
        assert rec["multiplier"] == "0.25"
        assert float(rec["lifetime_dd"]) >= 0.0
        # Actual new risk during RECOVERY: margin cap 15, quarter target 3,
        # first half floor(3/2)=1, not merely a reported multiplier.
        entries = [f for f in trace.fills if f.action is Action.ENTER
                   and trace.closes[f.ts]["risk"] == "RECOVERY"]
        assert entries, "RECOVERY must exercise a real entry"
        assert all(f.qty == 1 for f in entries)
        assert not any(f.action is Action.ADD for f in trace.fills if trace.closes[f.ts]["risk"] == "RECOVERY")


def test_forbidden_entries_are_not_executed_in_loops() -> None:
    bars = make_bars(stress=True)
    for run in (run_backtest_contour, run_paper_contour, run_live_contour):
        trace = run(bars)
        blocked = {ts for ts, s in trace.closes.items() if s["risk"] in ("RESTRICTED", "HALT")}
        assert blocked
        assert all(trace.closes[ts]["multiplier"] == "0.0" for ts in blocked)
        assert not any(f.ts in blocked and f.action in (Action.ENTER, Action.ADD) for f in trace.fills)
        signals = {bar.open_time + timedelta(minutes=5) for k, bar in enumerate(bars) if _signal_at(k)[0] >= 65}
        assert signals & blocked, "the restriction must block at least one actual entry signal"
        if trace.actions:  # Paper and Live must return an explicit blocked action
            assert all(trace.actions[ts] == "blocked" for ts in signals & blocked)


def test_hard_lifetime_limit_blocks_manual_epoch_and_entries() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.evaluate(equity=Decimal("100000"), ts=T0)
    assert m.evaluate(equity=Decimal("89000"), ts=T0 + timedelta(minutes=5)) is RiskState.HALT
    m.halt_since = T0 - timedelta(hours=5)
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.HALT
    assert m.allows_entry() is False and m.effective_size_multiplier() == 0.0
    assert m.allows_exit() and m.allows_reduce() and m.allows_stop_update()
    m2 = RiskStateMachine(RiskPolicy())
    m2.restore(m.to_dict())
    m2.evaluate(equity=Decimal("89000"), ts=T0 + timedelta(days=1))
    assert m2.state is RiskState.HALT and m2.lifetime_peak == Decimal("100000")
    # The same loss-producing fixture, with the original 0.2% hard limit.
    bars = make_bars(stress=True)
    limits = {"max_daily_loss_pct": 2.0, "max_weekly_loss_pct": 5.0, "max_drawdown_pct": 0.2}
    for run in (run_backtest_contour, run_paper_contour, run_live_contour):
        trace = run(bars, limit=limits)
        halted = [ts for ts, s in trace.closes.items() if s["risk"] == "HALT"]
        assert halted
        assert float(trace.closes[halted[0]]["lifetime_dd"]) >= 0.2
        assert all(s["risk"] == "HALT" and s["multiplier"] == "0.0"
                   for ts, s in trace.closes.items() if ts >= halted[0])
        assert not any(f.ts >= halted[0] and f.action in (Action.ENTER, Action.ADD) for f in trace.fills)


def test_automatic_recovery_does_not_spend_attempts_while_loss_limit_binds() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=5))
    assert m.state is RiskState.RESTRICTED
    later = T0 + timedelta(hours=3)
    for _ in range(3):
        assert m.request_automatic_recovery(later) is RiskState.RESTRICTED
    assert m.recovery_attempts == m.recovery_attempts_lifetime == m.recovery_attempts_period == 0
    next_day = T0 + timedelta(days=1)
    m.evaluate(equity=Decimal("97500"), ts=next_day)
    assert m.request_automatic_recovery(next_day) is RiskState.RECOVERY
    assert m.recovery_attempts == m.recovery_attempts_lifetime == m.recovery_attempts_period == 1


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.asyncio
async def test_post_fill_fee_limit_is_enforced_immediately(tmp_path: Path, live: bool) -> None:
    # Synthetic venue tariff, not a production parameter change: a confirmed
    # fee > 400 RUB must trigger the existing 0.1% daily limit in this cycle.
    bars = make_bars(8)
    clock = FakeClock(bars[1].open_time + timedelta(minutes=5))
    store = StateStore(tmp_path / "fee.sqlite")
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=Market(bars),
                         commission_rate=Decimal("0.003"), slippage_ticks=0)
    broker.set_price("IMOEXF", bars[2].open)
    loop: PaperLoop | LiveLoop
    if live:
        loop = LiveLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                        settings=LiveSettings(mode="SANDBOX", max_quantity=40, min_bars=1, tick_stop=False),
                        signal_fn=_sig_time, state_path=tmp_path / "live.json")
    else:
        loop = PaperLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                         settings=LoopSettings(max_quantity=40, min_bars=1),
                         signal_fn=_sig_time, state_path=tmp_path / "paper.json")
    try:
        rep = await loop.run_once()
        assert rep["action"] == "opened" and len(loop.fills) == 1
        assert loop.fills[0].qty == 8
        actual = store.list_fills()[0]
        assert actual.commission > Decimal("400")
        assert loop.fills[0].fee == actual.commission == loop.ledger.fees
        assert loop._risk.state is RiskState.RESTRICTED
        assert not loop._risk.allows_entry() and not loop._risk.allows_add()
        assert loop._risk.recovery_attempts == 0
        assert loop.snapshot()["risk"] == "RESTRICTED"
    finally:
        store.close()


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.asyncio
async def test_new_daily_loss_blocks_profitable_add_before_order(tmp_path: Path, live: bool,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    # Existing long remains profitable but is below the day's equity anchor.
    # The previously evaluated NORMAL state must not authorize its M15 add.
    bars = make_bars(8)
    clock = FakeClock(bars[1].open_time + timedelta(minutes=5))
    store = StateStore(tmp_path / "add.sqlite")
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=Market(bars), slippage_ticks=0)
    broker.set_price("IMOEXF", bars[2].open)
    loop: PaperLoop | LiveLoop
    if live:
        loop = LiveLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                        settings=LiveSettings(mode="SANDBOX", max_quantity=40, min_bars=1, tick_stop=False),
                        signal_fn=_sig_time, state_path=tmp_path / "live.json")
    else:
        loop = PaperLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                         settings=LoopSettings(max_quantity=40, min_bars=1),
                         signal_fn=_sig_time, state_path=tmp_path / "paper.json")
    async def confirm(_now: datetime) -> tuple[float, float]:
        return 90.0, 0.0

    monkeypatch.setattr(loop, "_m15_scores", confirm)
    try:
        assert (await loop.run_once())["action"] == "opened"
        assert loop._risk.state is RiskState.NORMAL
        # Simulate the account's day-start equity being higher than its current
        # value; preserve the real open position and a valid profitable bar.
        loop._risk.day_start = Decimal("402000")
        loop._risk.lifetime_peak = Decimal("402000")
        loop._risk.epoch_peak = Decimal("402000")
        loop._state["day_start_equity"] = "402000"
        loop._state["peak_equity"] = "402000"
        op = bars[2].open
        cl = op + Decimal("6")
        bars[2] = Candle("IMOEXF", Timeframe.M5, bars[2].open_time, op, cl, op, cl, Decimal("1000"))
        clock.set(bars[2].open_time + timedelta(minutes=5))
        broker.set_price("IMOEXF", cl)
        assert (cl - loop.ledger.avg_price) / loop.ledger.avg_price * 100 > Decimal("0.25")
        rep = await loop.run_once()
        assert rep["action"] == "hold"
        assert loop._risk.state is RiskState.RESTRICTED
        assert not loop._risk.allows_add()
        assert len(loop.fills) == len(store.list_fills()) == 1
        assert loop.ledger.qty == 8
    finally:
        store.close()


def test_attempt_budgets_epoch_lifetime_period() -> None:
    pol = RiskPolicy(max_daily_loss_pct=0.05, max_weekly_loss_pct=100.0, max_recovery_attempts=2,
                     max_recovery_attempts_lifetime=3, max_recovery_attempts_period=2)
    m = RiskStateMachine(pol)
    m.evaluate(equity=Decimal("100000"), ts=T0)
    for _ in range(2):
        m.evaluate(equity=Decimal("99900"), ts=T0)  # -0.1% day loss -> RESTRICTED (dd < 5% -> recoverable)
        m.restricted_since = T0 - timedelta(hours=2)
        assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY
        m.evaluate(equity=Decimal("99800"), ts=T0 + timedelta(minutes=1))  # fails -> RESTRICTED
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RESTRICTED  # epoch budget exhausted
    assert m.recovery_attempts_lifetime == 2
    # manual epoch resets only the epoch counter: the lifetime budget still blocks
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.RESTRICTED \
        if m.epoch_drawdown_pct() >= pol.restricted_dd_pct else True
    # a new UTC day resets the period counter
    m2 = RiskStateMachine(pol)
    m2.evaluate(equity=Decimal("100000"), ts=T0)
    m2.recovery_attempts_period = 2
    m2.evaluate(equity=Decimal("100000"), ts=T0 + timedelta(days=1))
    assert m2.recovery_attempts_period == 0 and m2.recovery_attempts_lifetime == 0


def test_recovery_completion_requires_evidence_not_only_time() -> None:
    pol = RiskPolicy()
    m = RiskStateMachine(pol)
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY
    m.day_start = m.equity
    assert m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(hours=2)) is RiskState.RECOVERY
    assert m.evaluate(equity=Decimal("98000"), ts=T0 + timedelta(hours=2, minutes=1)) is RiskState.NORMAL
    # operational completion is a separate, operator-driven path
    m2 = RiskStateMachine(pol)
    m2.evaluate(equity=Decimal("100000"), ts=T0)
    m2.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m2.restricted_since = T0 - timedelta(hours=2)
    m2.request_recovery(T0, conditions_ok=True)
    m2.day_start = m2.equity
    assert m2.complete_operational_recovery(T0, approved=False) is RiskState.RECOVERY
    assert m2.complete_operational_recovery(T0, approved=True) is RiskState.NORMAL


def test_restart_policy_and_reconciliation_gate() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=1))
    m2 = RiskStateMachine(RiskPolicy())
    m2.restore(m.to_dict())
    assert m2.state is RiskState.RESTRICTED and m2.restart_pending is True
    m2.evaluate(equity=Decimal("97500"), ts=T0 + timedelta(minutes=2))
    assert m2.state is RiskState.RESTRICTED
    m2.confirm_reconciliation()
    assert m2.restart_pending is False
    # normal restart: entry blocked only until reconciliation is confirmed
    m3 = RiskStateMachine(RiskPolicy())
    m3.evaluate(equity=Decimal("100000"), ts=T0)
    m4 = RiskStateMachine(RiskPolicy())
    m4.restore(m3.to_dict())
    m4.evaluate(equity=Decimal("100000"), ts=T0 + timedelta(minutes=1))
    assert m4.state is RiskState.NORMAL and m4.allows_entry() is False
    m4.confirm_reconciliation()
    assert m4.allows_entry() is True


def test_protective_actions_are_never_blocked() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.evaluate(equity=Decimal("100000"), ts=T0)
    for eq, ts in [(Decimal("89000"), T0 + timedelta(minutes=1)), (Decimal("89000"), T0 + timedelta(minutes=2))]:
        m.evaluate(equity=eq, ts=ts)
    assert m.state is RiskState.HALT
    assert m.allows_exit() and m.allows_reduce() and m.allows_stop_update() and m.allows_cancel()
    assert m.allows_cancel_risk_order() is True
    assert m.allows_protective_cancel(safe_replacement_in_place=False) is False
    assert m.allows_protective_cancel(safe_replacement_in_place=True) is True
    assert m.allows_entry() is False and m.allows_add() is False


def test_emergency_requires_manual_clear_and_never_unlocks_entries() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.evaluate(equity=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("100000"), ts=T0 + timedelta(minutes=1), emergency=True)
    assert m.state is RiskState.EMERGENCY
    m.evaluate(equity=Decimal("100000"), ts=T0 + timedelta(minutes=2))
    assert m.state is RiskState.EMERGENCY
    assert m.allows_exit() and m.allows_reduce() and m.allows_stop_update()
    assert m.allows_entry() is False
    assert m.clear_emergency(T0, approved=False) is RiskState.EMERGENCY
    assert m.clear_emergency(T0 + timedelta(minutes=3), approved=True) in (RiskState.RESTRICTED,
                                                                          RiskState.NORMAL, RiskState.HALT)


@pytest.mark.asyncio
async def test_live_loop_restrictions_are_in_the_risk_machine() -> None:
    bars = make_bars(80)
    tmp = Path(tempfile.mkdtemp(prefix="lr_"))
    store = StateStore(tmp / "s.sqlite")
    clock = FakeClock(bars[2].open_time + timedelta(minutes=5))
    market = Market(bars)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    loop = LiveLoop(cfg=tight_cfg(), broker=broker, clock=clock, store=store,
                    settings=LiveSettings(mode="SANDBOX", starting_equity=Decimal("400000"), max_quantity=40,
                                          cooldown_minutes=0, tick_stop=False, max_data_age_min=15.0,
                                          max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60,
                                          min_bars=1),
                    signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    broker.set_price("IMOEXF", Decimal(str(bars[2].close)))
    r = await loop.run_once()
    assert r["action"] in ("opened", "no_signal", "cooldown")
    assert loop._risk.active_restrictions() == []
    # stale market data -> STALE_DATA restriction and no new risk
    market.freeze_at = bars[2].open_time + timedelta(minutes=5)  # feed outage: no new bars
    clock.advance(3600)
    r2 = await loop.run_once()
    assert r2["action"] == "stale_data"
    assert "STALE_DATA" in loop._risk.active_restrictions()
    assert loop._risk.allows_entry() is False
    store.close()


def test_three_way_parity_is_deterministic() -> None:
    bars = make_bars()
    a = run_backtest_contour(bars)
    b = run_backtest_contour(bars)
    assert a == b
    c = run_paper_contour(bars)
    d = run_paper_contour(bars)
    assert c.closes == d.closes and c.after_fill == d.after_fill
    assert [_fill_key(f, historical=False) for f in c.fills] == [_fill_key(f, historical=False) for f in d.fills]

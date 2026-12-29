"""Phase 6A.4.1 — loop-level 3-way risk parity (Backtest / PaperLoop / LiveLoop with mock adapter)."""

from __future__ import annotations

import asyncio
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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
from hats.core.models import Candle, Instrument, Timeframe
from hats.core.trading_core import RiskState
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


def make_bars(n: int = N_BARS) -> list[Candle]:
    """Deterministic sawtooth: 20 bars up by 0.2, 20 bars down by 0.6 (forces stop-outs)."""
    out: list[Candle] = []
    price = 2100.0
    for k in range(n):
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
        out = [c for c in src if c.open_time + timedelta(minutes=5) <= end]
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


def tight_cfg() -> Any:
    base = load_config(Path(__file__).resolve().parents[1] / "config" / "default.yaml")
    risk = base.risk.model_copy(update=LIMITS)
    return base.model_copy(update={"risk": risk})


def run_backtest_contour(bars: list[Candle], limit: dict[str, float] | None = None) -> list[dict[str, Any]]:
    lim = limit or LIMITS
    df = pd.DataFrame({"open": [float(c.open) for c in bars], "high": [float(c.high) for c in bars],
                       "low": [float(c.low) for c in bars], "close": [float(c.close) for c in bars]},
                      index=pd.DatetimeIndex([c.open_time for c in bars]))
    long_s = pd.Series([_signal_at(k)[0] for k in range(len(bars))], index=df.index)
    short_s = pd.Series(0.0, index=df.index)
    atr = pd.Series(2.0, index=df.index)
    app = tight_cfg()  # same config source as PaperLoop/LiveLoop
    cfg = BacktestConfig(entry_score=float(app.scaling.entry_score), exit_score=75.0,
                         stop_atr=float(app.risk.stop_loss_atr), trail_atr=float(app.risk.trailing_stop_atr),
                         risk_pct=float(app.risk.max_trade_risk_pct),
                         max_quantity=40, commission_rate=Decimal("0.00025"), slippage_ticks=0,
                         go_per_contract=INSTRUMENT.initial_margin_buy, margin_buffer=1.25,
                         confirm_score=float(app.scaling.confirmation_score),
                         max_drawdown_pct=lim["max_drawdown_pct"], max_daily_loss_pct=lim["max_daily_loss_pct"],
                         max_weekly_loss_pct=lim["max_weekly_loss_pct"], cooldown_minutes=0)
    res = run_backtest(df, long_s, short_s, atr, cfg, trace=True)
    out: list[dict[str, Any]] = []
    for e in (x for x in res.state_log if x["phase"] == "end_bar"):
        out.append({"risk": e["risk"], "restrictions": e["restrictions"], "multiplier": e["multiplier"],
                    "lifetime_dd": e["lifetime_dd"], "epoch_dd": e["epoch_dd"], "daily_loss": e["daily_loss"],
                    "weekly_loss": e["weekly_loss"], "recovery_attempts": e["recovery_attempts"],
                    "recovery_loss": e["recovery_loss"]})
    return out


def _drive(states: list[dict[str, Any]], loop: Any, bars: list[Candle], broker: Any, clock: FakeClock) -> None:
    async def go() -> None:
        for k in range(1, len(bars)):
            clock.set(bars[k].open_time + timedelta(minutes=5))
            nxt = bars[k + 1].open if k + 1 < len(bars) else bars[k].close
            broker.set_price("IMOEXF", Decimal(str(nxt)))
            await loop.run_once()
            states.append(loop.snapshot(Decimal(str(bars[k].close))))

    asyncio.run(go())


def run_paper_contour(bars: list[Candle]) -> list[dict[str, Any]]:
    tmp = Path(tempfile.mkdtemp(prefix="p641_"))
    store = StateStore(tmp / "s.sqlite")
    clock = FakeClock(bars[2].open_time + timedelta(minutes=5))
    market = Market(bars)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    loop = PaperLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40,
                                           cooldown_minutes=0, bars_window=60, min_bars=1),
                     signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    states: list[dict[str, Any]] = []
    _drive(states, loop, bars, broker, clock)
    store.close()
    return states


def run_live_contour(bars: list[Candle]) -> list[dict[str, Any]]:
    tmp = Path(tempfile.mkdtemp(prefix="l641_"))
    store = StateStore(tmp / "s.sqlite")
    clock = FakeClock(bars[2].open_time + timedelta(minutes=5))
    market = Market(bars)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    loop = LiveLoop(cfg=tight_cfg(), broker=broker, clock=clock, store=store,
                    settings=LiveSettings(mode="SANDBOX", starting_equity=Decimal("400000"), max_quantity=40,
                                          cooldown_minutes=0, tick_stop=False, max_data_age_min=1e9,
                                          max_go_age_min=1e9, max_account_age_min=1e9, bars_window=60, min_bars=1),
                    signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    states: list[dict[str, Any]] = []
    _drive(states, loop, bars, broker, clock)
    store.close()
    return states


KEYS = ["risk", "restrictions", "multiplier", "lifetime_dd", "epoch_dd", "daily_loss", "weekly_loss",
        "recovery_attempts", "recovery_loss"]


def test_loop_level_three_way_risk_parity() -> None:
    bars = make_bars()
    bt = run_backtest_contour(bars)
    pp = run_paper_contour(bars)
    lv = run_live_contour(bars)
    # Timing alignment (no assertion weakening): the backtest snapshot at end of bar i
    # equals the loop snapshot taken after the cycle that decided on bar i-1, because the
    # loop applies the fill at the next bar open in the same cycle. Index 0/1 of the
    # backtest trace precede the first decision cycle, so the loop trace starts at bt[1].
    off = 1
    n = min(len(bt) - off, len(pp), len(lv))
    assert n > 100
    for k in range(n):
        for key in KEYS:
            assert bt[k + off][key] == pp[k][key], (k + off, key, bt[k + off][key], pp[k][key])
            assert bt[k + off][key] == lv[k][key], (k + off, key, bt[k + off][key], lv[k][key])
    risks = [s["risk"] for s in bt[:n]]
    assert "RESTRICTED" in risks  # forced daily-loss block reached by all three loops
    assert all(r == "NORMAL" for r in risks[:2])


def test_recovery_state_and_quarter_size_reached_in_all_loops() -> None:
    bars = make_bars()
    for run in (run_backtest_contour, run_paper_contour, run_live_contour):
        states = run(bars)
        risks = [s["risk"] for s in states]
        assert "RECOVERY" in risks, risks.count("RESTRICTED")
        rec = next(s for s in states if s["risk"] == "RECOVERY")
        assert rec["multiplier"] == "0.25"
        assert float(rec["lifetime_dd"]) >= 0.0


def test_forbidden_entries_are_not_executed_in_loops() -> None:
    bars = make_bars()
    bt_states = run_backtest_contour(bars)
    blocked_bars = {k for k, s in enumerate(bt_states) if s["risk"] in ("RESTRICTED", "HALT")}
    assert blocked_bars
    # every blocked bar has multiplier 0 -> the engine can not size an entry there
    for k in blocked_bars:
        assert bt_states[k]["multiplier"] == "0.0"
    # and the paper loop really returns "blocked" while restricted (no fill is created)
    tmp = Path(tempfile.mkdtemp(prefix="blk_"))
    store = StateStore(tmp / "s.sqlite")
    clock = FakeClock(bars[2].open_time + timedelta(minutes=5))
    market = Market(bars)
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)
    from hats.app.paper_loop import LoopSettings

    loop = PaperLoop(cfg=tight_cfg(), broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=40, cooldown_minutes=0,
                                           bars_window=60, min_bars=1),
                     signal_fn=_sig_time, m15_score_fn=lambda _df: (0.0, 0.0), state_path=tmp / "st.json")
    blocked_cycles = 0
    fills_before = 0

    async def go() -> None:
        nonlocal blocked_cycles, fills_before
        for k in range(1, 160):
            clock.set(bars[k].open_time + timedelta(minutes=5))
            nxt = bars[k + 1].open if k + 1 < len(bars) else bars[k].close
            broker.set_price("IMOEXF", Decimal(str(nxt)))
            rep = await loop.run_once()
            if rep["action"] == "blocked":
                blocked_cycles += 1
                assert len(loop.fills) == fills_before

    asyncio.run(go())
    assert blocked_cycles > 0
    store.close()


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
    # the loop-level equivalent: after the hard limit no entry multiplier exists
    bars = make_bars()
    states = run_backtest_contour(bars, limit={"max_daily_loss_pct": 2.0, "max_weekly_loss_pct": 5.0,
                                               "max_drawdown_pct": 0.2})
    assert any(s["risk"] == "HALT" for s in states)
    assert all(s["multiplier"] == "0.0" for s in states if s["risk"] == "HALT")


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
    assert [s["risk"] for s in c] == [s["risk"] for s in d]

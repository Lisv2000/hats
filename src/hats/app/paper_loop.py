"""PAPER trading loop on the Unified Trading Core (Phase 6A.2).

The loop no longer implements entry/add/stop/trailing/PnL logic itself:
- TradeDecisionEngine   -> entry (50%), add (50% on M15 confirmation), exit_on_stop, stop_after_add, trail_stop
- PortfolioLedger       -> the only source of position and money state (qty, avg price, realized, fees, equity)
- PositionStateMachine  -> FLAT / ENTRY_PENDING / POSITION_50 / ADD_PENDING / POSITION_100 / EXIT_PENDING
- RiskStateMachine      -> NORMAL / RESTRICTED / HALT / EMERGENCY with persisted anchors
- Confirmed broker fill -> FillEvent with actual quantity, price, fee and fill_id

The broker (PaperBroker) is only the execution venue: it receives market orders and returns fills.
Signals are computed on CLOSED candles only. No LIVE path exists in this module.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd

from hats.app.control import ControlFile, ControlState
from hats.broker.base import BrokerUnavailableError
from hats.broker.paper import DEFAULT_COMMISSION_RATE, PaperBroker
from hats.core.clock import Clock
from hats.core.config import AppConfig
from hats.core.logging import log_event
from hats.core.models import Candle, OrderRequest, OrderStatus, OrderType, Position, Side, Timeframe
from hats.core.trading_core import (
    Action,
    CoreConfig,
    Decision,
    FillEvent,
    PortfolioLedger,
    PositionState,
    PositionStateMachine,
    RiskState,
    RiskStateMachine,
    TradeDecisionEngine,
)
from hats.indicators import atr as atr_indicator
from hats.risk import KillSwitch
from hats.storage.store import StateStore
from hats.strategy import WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series

STATE_SCHEMA = 2


@dataclass(frozen=True)
class LoopSettings:
    symbol: str = "IMOEXF"
    starting_equity: Decimal = Decimal("400000")
    bars_window: int = 240
    min_bars: int = 60
    max_quantity: int = 20
    cooldown_minutes: int = 60
    add_min_profit_pct: float = 0.25
    entry_timeframe: str = "M5"  # "M5" | "M15": timeframe of the FIRST entry signal (and its ATR)
    exit_on_opposite_m15: bool = True  # close on opposite M15 confirmation >= confirmation_score
    m15_bars_window: int = 96
    m15_min_bars: int = 20
    # Kept for backward compatibility of call sites; the unified core has no timeout/distance gate
    # (both are None in the default configuration, i.e. disabled).
    add_confirm_timeout_min: int | None = None
    add_max_distance_atr: float | None = None


@dataclass(frozen=True)
class SignalSnapshot:
    long_score: float
    short_score: float
    atr: Decimal


def candles_to_frame(candles: list[Candle]) -> pd.DataFrame:
    data = {
        "open": [float(c.open) for c in candles],
        "high": [float(c.high) for c in candles],
        "low": [float(c.low) for c in candles],
        "close": [float(c.close) for c in candles],
        "volume": [float(c.volume) for c in candles],
        "volume_buy": [float(c.volume_buy or 0) for c in candles],
        "volume_sell": [float(c.volume_sell or 0) for c in candles],
    }
    return pd.DataFrame(data, index=pd.DatetimeIndex([c.open_time for c in candles]))


def _last_value(series: pd.Series) -> float:
    value = series.iloc[-1]
    return float(value) if pd.notna(value) else 0.0


def default_m15_scores(df: pd.DataFrame) -> tuple[float, float]:
    """M15 confirmation scores (LONG, SHORT) from closed M15 candles."""
    sig = component_signals(df)
    return _last_value(score_series(sig, WEIGHTS_M15, "LONG")), _last_value(score_series(sig, WEIGHTS_M15, "SHORT"))


def default_signal_fn(df: pd.DataFrame) -> SignalSnapshot:
    sig = component_signals(df)
    long_score = _last_value(score_series(sig, WEIGHTS_M5, "LONG"))
    short_score = _last_value(score_series(sig, WEIGHTS_M5, "SHORT"))
    atr_series = atr_indicator(df["high"], df["low"], df["close"], 14)
    atr_last = atr_series.iloc[-1]
    atr_value = Decimal(str(round(float(atr_last), 4))) if pd.notna(atr_last) else Decimal("0")
    return SignalSnapshot(long_score=long_score, short_score=short_score, atr=atr_value)


class PaperLoop:
    def __init__(
        self,
        *,
        cfg: AppConfig,
        broker: PaperBroker,
        store: StateStore,
        clock: Clock,
        settings: LoopSettings | None = None,
        signal_fn: Callable[[pd.DataFrame], SignalSnapshot] | None = None,
        m15_score_fn: Callable[[pd.DataFrame], tuple[float, float]] | None = None,
        state_path: str | Path | None = None,
        control_path: str | Path | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._cfg = cfg
        self._broker = broker
        self._store = store
        self._clock = clock
        self._settings = settings or LoopSettings()
        self._signal_fn: Callable[[pd.DataFrame], SignalSnapshot] = signal_fn or default_signal_fn
        self._m15_score_fn: Callable[[pd.DataFrame], tuple[float, float]] = m15_score_fn or default_m15_scores
        self._state_path = Path(state_path) if state_path else None
        self._control: ControlFile | None = ControlFile(control_path) if control_path else None
        self._logger = logger or logging.getLogger("hats.loop")
        self._kill = KillSwitch()

        # Unified core objects; configuration is refreshed on every cycle (GO depends on the instrument).
        self._core_cfg = self._build_core_cfg(go=None)
        self._engine = TradeDecisionEngine(self._core_cfg)
        self._ledger = PortfolioLedger(self._core_cfg, starting_equity=self._settings.starting_equity)
        self._psm = PositionStateMachine()
        self._risk = RiskStateMachine(
            max_dd_pct=float(cfg.risk.max_drawdown_pct),
            max_day_pct=float(cfg.risk.max_daily_loss_pct),
            max_week_pct=float(cfg.risk.max_weekly_loss_pct),
        )
        self._state: dict[str, Any] = self._default_state()
        self._fills: list[FillEvent] = []
        self._load_state()

    # ------------------------------------------------------------- core config
    def _build_core_cfg(self, go: Decimal | None) -> CoreConfig:
        s = self._settings
        return CoreConfig(
            point_value=Decimal("10"),
            commission_rate=DEFAULT_COMMISSION_RATE,
            starting_equity=s.starting_equity,
            go_per_contract=go if go is not None and go > 0 else None,
            risk_pct_total=float(self._cfg.risk.max_trade_risk_pct),
            max_quantity=s.max_quantity,
            stop_atr=float(self._cfg.risk.stop_loss_atr),
            trail_atr=float(self._cfg.risk.trailing_stop_atr),
            entry_score=float(self._cfg.scaling.entry_score),
            confirmation_score=float(self._cfg.scaling.confirmation_score),
            add_min_profit_pct=s.add_min_profit_pct,
            max_adds=int(self._cfg.scaling.max_initial_adds),
            cooldown_minutes=float(s.cooldown_minutes),
            add_confirm_timeout_min=(float(s.add_confirm_timeout_min)
                                     if s.add_confirm_timeout_min is not None else None),
            add_max_distance_atr=(float(s.add_max_distance_atr)
                                  if s.add_max_distance_atr is not None else None),
        )

    # ------------------------------------------------------------- state
    def _default_state(self) -> dict[str, Any]:
        start = str(self._settings.starting_equity)
        return {"schema": STATE_SCHEMA, "ledger": None, "psm": None, "stop": None, "side": "",
                "opened_at": None, "last_exit": None, "day": None, "week": None,
                "day_start_equity": start, "week_start_equity": start, "peak_equity": start,
                "reconcile_required": False, "cycles": 0}

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            loaded = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(loaded, dict):
            return
        if loaded.get("schema") == STATE_SCHEMA:
            self._state.update(loaded)
            if isinstance(loaded.get("ledger"), dict):
                self._ledger.restore(loaded["ledger"])
            if isinstance(loaded.get("psm"), dict):
                self._psm.restore(loaded["psm"])
            if isinstance(loaded.get("risk"), dict):
                self._risk.restore(loaded["risk"])
        else:
            # legacy state (schema 1): keep anchors/stop, adopt the position from the broker on the first cycle
            for key in ("day", "week", "day_start_equity", "week_start_equity", "peak_equity",
                        "last_exit", "opened_at", "cycles"):
                if key in loaded:
                    self._state[key] = loaded[key]
            raw_stop = loaded.get("stop")
            if isinstance(raw_stop, dict):
                self._state["stop"] = str(raw_stop.get("stop_price", "")) or None
                self._state["side"] = str(raw_stop.get("side", ""))
            self._state["ledger"] = None

    def _save_state(self) -> None:
        if self._state_path is not None:
            self._state_path.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _persist(self) -> None:
        st = self._state
        st["ledger"] = self._ledger.to_dict()
        st["psm"] = self._psm.to_dict()
        st["risk_state"] = self._risk.state.value
        st["risk"] = self._risk.to_dict()
        self._save_state()

    # ------------------------------------------------------------- reconciliation
    def _adopt(self, pos_row: Position | None, broker_qty: int) -> None:
        """Adopt the broker position into the ledger (fresh start or manual reconciliation)."""
        fees = sum((f.commission for f in self._store.list_fills()), Decimal("0"))
        self._ledger.fees = fees
        if broker_qty == 0 or pos_row is None:
            self._ledger.qty = 0
            self._ledger.avg_price = Decimal("0")
            self._psm.state = PositionState.FLAT
            self._psm.target_qty = 0
            self._psm.adds_done = 0
            self._state["side"] = ""
            self._state["stop"] = None
            return
        self._ledger.qty = broker_qty
        self._ledger.avg_price = pos_row.avg_price
        self._ledger.realized = pos_row.realized_pnl
        self._psm.state = PositionState.POSITION_50
        self._state["side"] = "LONG" if broker_qty > 0 else "SHORT"
        self._state["stop"] = None  # re-derived from ATR on the next cycle

    def _reconcile(self, pos_row: Position | None, broker_qty: int) -> None:
        st = self._state
        ledger_qty = int(self._ledger.qty)
        if broker_qty == ledger_qty:
            st["reconcile_required"] = False
            if broker_qty != 0 and not st.get("side"):
                st["side"] = "LONG" if ledger_qty > 0 else "SHORT"
            return
        if st.get("ledger") is None:
            # no trusted ledger state yet: adopt the venue position instead of blocking
            self._adopt(pos_row, broker_qty)
            st["reconcile_required"] = False
            return
        st["reconcile_required"] = True

    async def reconcile(self) -> dict[str, Any]:
        """Manual reconciliation: adopt the broker position into the ledger and lift the block."""
        positions = await self._broker.get_positions()
        pos_row = next((p for p in positions if p.symbol == self._settings.symbol), None)
        broker_qty = int(pos_row.quantity) if pos_row is not None else 0
        self._adopt(pos_row, broker_qty)
        self._state["reconcile_required"] = False
        self._persist()
        return {"action": "reconciled", "broker_qty": broker_qty, "ledger_qty": int(self._ledger.qty)}

    # ------------------------------------------------------------- risk anchors
    def _refresh_anchors(self, now: datetime, equity: Decimal) -> None:
        st = self._state
        utc_now = now.astimezone(UTC)  # day/week keys must match the backtest (UTC bar time)
        today = utc_now.date().isoformat()
        iso = utc_now.isocalendar()
        week = f"{iso[0]}-{iso[1]:02d}"
        if st.get("day") != today:
            st["day"] = today
            st["day_start_equity"] = str(equity)
        if st.get("week") != week:
            st["week"] = week
            st["week_start_equity"] = str(equity)
        peak = max(Decimal(str(st.get("peak_equity", equity))), equity)
        st["peak_equity"] = str(peak)

    def _minutes_since_open(self, now: datetime) -> float | None:
        opened = self._state.get("opened_at")
        if not opened:
            return None
        try:
            opened_dt = datetime.fromisoformat(str(opened))
        except ValueError:
            return None
        return (now - opened_dt).total_seconds() / 60.0

    def _minutes_since_exit(self, now: datetime) -> float | None:
        last = self._state.get("last_exit")
        if not last:
            return None
        try:
            last_dt = datetime.fromisoformat(str(last))
        except ValueError:
            return None
        return (now - last_dt).total_seconds() / 60.0

    def _in_cooldown(self, now: datetime) -> bool:
        last = self._state.get("last_exit")
        if not last:
            return False
        try:
            last_dt = datetime.fromisoformat(str(last))
        except ValueError:
            return False
        return now - last_dt < timedelta(minutes=self._settings.cooldown_minutes)

    def _reset_position(self, now: datetime) -> None:
        st = self._state
        st["stop"] = None
        st["side"] = ""
        st["opened_at"] = None
        st["last_exit"] = now.isoformat()

    def _current_stop(self, side: str, price: Decimal, atr: Decimal) -> Decimal:
        raw = self._state.get("stop")
        if isinstance(raw, str) and raw:
            return Decimal(raw)
        if isinstance(raw, (int, float, Decimal)):
            return Decimal(str(raw))
        # restore fallback: same rule as the initial stop of the core
        stop = self._engine.initial_stop(side=side, price=price, atr=atr if atr > 0 else Decimal("0.01"))
        self._state["stop"] = str(stop)
        return stop

    # ------------------------------------------------------------- execution
    async def _execute(self, decision: Decision, price: Decimal | None, now: datetime,
                       kind: str = "FULL") -> FillEvent:
        """Send a market order to the paper broker and record the fill in the core (ledger + PSM)."""
        order_side = Side.SELL if decision.action is Action.EXIT and decision.side == "LONG" else (
            Side.BUY if decision.action is Action.EXIT else (Side.BUY if decision.side == "LONG" else Side.SELL))
        if price is not None:
            self._broker.set_price(self._settings.symbol, price)
        order = await self._broker.place_order(OrderRequest(
            client_order_id=f"{decision.action.value.lower()}-{uuid4().hex}", symbol=self._settings.symbol,
            side=order_side, order_type=OrderType.MARKET, quantity=decision.qty))
        fills = self._store.fills_for_order(order.order_id)
        # PaperBroker's market-order contract is exactly one synchronous full fill.
        # Never invent a full fill, price or fee if that contract is violated.
        if (order.status is not OrderStatus.FILLED or len(fills) != 1
                or fills[0].quantity != decision.qty or fills[0].side is not order_side):
            self._state["reconcile_required"] = True
            self._risk.set_restriction("UNRESOLVED_ORDER", "paper fill missing or incomplete", ts=now)
            self._persist()
            raise RuntimeError("paper order requires reconciliation: missing or incomplete fill")
        confirmed = fills[0]
        self._psm.on_decision(decision)
        fill = FillEvent(confirmed.ts, decision.side, decision.action, int(confirmed.quantity),
                         confirmed.price, confirmed.commission, kind, confirmed.fill_id)
        self._ledger.apply_fill(fill)
        self._psm.on_fill(fill, self._ledger)
        if not any(f.fill_id == fill.fill_id for f in self._fills):
            self._fills.append(fill)
        return fill

    # ------------------------------------------------------------- diagnostics
    @property
    def fills(self) -> list[FillEvent]:
        return list(self._fills)

    @property
    def ledger(self) -> PortfolioLedger:
        return self._ledger

    def snapshot(self, price: Decimal | None = None) -> dict[str, str]:
        """Core state snapshot (used by the parity harness and diagnostics)."""
        met = self._risk.metrics()
        out = {"psm": self._psm.state.value, "risk": self._risk.state.value, "qty": str(self._ledger.qty),
               "avg": str(self._ledger.avg_price), "realized": str(self._ledger.realized),
               "fees": str(self._ledger.fees), "stop": str(self._state.get("stop") or ""),
               "restrictions": ",".join(met.active_restrictions),
               "multiplier": str(self._risk.effective_size_multiplier()),
               "lifetime_dd": str(round(met.lifetime_drawdown_pct, 6)),
               "epoch_dd": str(round(met.risk_epoch_drawdown_pct, 6)),
               "daily_loss": str(round(met.daily_loss_pct, 6)),
               "weekly_loss": str(round(met.weekly_loss_pct, 6)),
               "recovery_attempts": str(met.recovery_attempts),
               "recovery_loss": str(round(met.recovery_loss_pct, 6))}
        if price is not None:
            fin = self._ledger.financials(price)
            for key in ("unrealized", "funding", "cash", "equity", "used_margin", "free_margin"):
                out[key] = fin[key]
        return out

    # ------------------------------------------------------------- loop
    async def run_once(self) -> dict[str, Any]:
        st = self._state
        st["cycles"] = int(st.get("cycles", 0)) + 1
        now = self._clock.now()
        start = now - timedelta(minutes=5 * self._settings.bars_window + 120)
        candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M5, start, now)
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.min_bars:
            self._persist()
            return {"action": "no_data", "bars": len(closed)}

        df = candles_to_frame(closed[-self._settings.bars_window:])
        snap = self._signal_fn(df)
        if self._settings.entry_timeframe.upper() == "M15":
            m15_snapshot = await self._m15_snapshot(now)
            if m15_snapshot is None:
                self._persist()
                return {"action": "no_data", "bars": len(closed), "timeframe": "M15"}
            snap = m15_snapshot

        instrument = await self._broker.get_instrument(self._settings.symbol)
        self._core_cfg = self._build_core_cfg(go=instrument.initial_margin_buy)
        self._core_cfg = replace(self._core_cfg, point_value=instrument.point_value)
        self._engine = TradeDecisionEngine(self._core_cfg)
        self._ledger.cfg = self._core_cfg

        m15_pair: tuple[float, float] | None
        if self._settings.entry_timeframe.upper() == "M15":
            m15_pair = (snap.long_score, snap.short_score)
        else:
            m15_pair = await self._m15_scores(now)

        # --- reconciliation: the ledger must agree with the venue before any new risk
        positions = await self._broker.get_positions()
        pos_row = next((p for p in positions if p.symbol == self._settings.symbol), None)
        broker_qty = int(pos_row.quantity) if pos_row is not None else 0
        self._reconcile(pos_row, broker_qty)
        if st.get("reconcile_required"):
            self._persist()
            return {"action": "reconcile_required", "broker_qty": broker_qty, "ledger_qty": int(self._ledger.qty)}
        self._risk.confirm_reconciliation()
        if "BROKER_UNAVAILABLE" in self._risk.active_restrictions():
            try:
                await self._broker.get_last_price(self._settings.symbol)
            except BrokerUnavailableError:
                pass
            else:
                self._risk.clear_restriction("BROKER_UNAVAILABLE")

        bar = closed[-1]
        last_close = Decimal(str(bar.close))
        bar_open = Decimal(str(bar.open))
        bar_high = Decimal(str(bar.high))
        bar_low = Decimal(str(bar.low))
        control = self._control.read() if self._control is not None else ControlState()

        equity = self._ledger.equity(last_close)
        self._store.add_equity(now, equity, "paper_loop")
        emergency = control.emergency_close or self._kill.tripped

        def _apply_risk(eq_now: Decimal, *, attempt_recovery: bool = True) -> RiskState:
            """Evaluate risk on ACTUAL market equity (never on an assumed stop price)."""
            self._refresh_anchors(now, eq_now)
            st_r = self._risk.evaluate(equity=eq_now, peak=Decimal(str(st["peak_equity"])),
                                       day_start=Decimal(str(st["day_start_equity"])),
                                       week_start=Decimal(str(st["week_start_equity"])), emergency=emergency, ts=now)
            if st_r is RiskState.EMERGENCY and not emergency:
                st_r = self._risk.clear_emergency(now, approved=True)
            if attempt_recovery and st_r in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
                st_r = self._risk.request_automatic_recovery(
                    now, conditions_ok=not bool(st.get("reconcile_required"))
                    and not self._risk.has_critical_restriction())
            return st_r

        async def _post_fill_risk(fallback: Decimal) -> None:
            # Include slippage versus the current quote. On quote failure persist
            # the confirmed execution and fail closed to any further risk increase.
            try:
                mark = await self._broker.get_last_price(self._settings.symbol)
            except BrokerUnavailableError:
                self._risk.set_restriction("BROKER_UNAVAILABLE", "post-fill quote unavailable", ts=now)
                mark = fallback
            _apply_risk(self._ledger.equity(mark), attempt_recovery=False)

        qty = int(self._ledger.qty)

        if qty != 0 and (control.emergency_close or control.state == "STOP" or self._kill.tripped):
            side = "LONG" if qty > 0 else "SHORT"
            reason = "emergency_close" if control.emergency_close else "stop_state"
            dec = Decision(Action.EXIT, side=side, qty=abs(qty), reason=reason)
            fill = await self._execute(dec, None, now)
            self._reset_position(now)
            _apply_risk(self._ledger.equity(last_close))
            self._persist()
            return {"action": "emergency_exit", "side": side, "qty": abs(qty), "price": str(fill.price),
                    "reason": reason}
        if qty == 0 and (control.state in ("PAUSE", "STOP") or control.emergency_close or self._kill.tripped):
            self._persist()
            return {"action": "paused", "control": control.state}

        if qty != 0:
            side = "LONG" if qty > 0 else "SHORT"
            st["side"] = side
            stop = self._current_stop(side=side, price=last_close, atr=snap.atr)

            # 1) protective stop inside the bar: fill at the stop, or at the open on a gap
            hit = bar_low <= stop if side == "LONG" else bar_high >= stop
            if hit:
                gap = (bar_open <= stop) if side == "LONG" else (bar_open >= stop)
                px = bar_open if gap else stop
                dec = self._engine.exit_on_stop(side=side, price=px, stop=stop, qty=abs(qty))
                if dec.action is Action.EXIT:
                    fill = await self._execute(dec, px, now)
                    self._reset_position(now)
                    _apply_risk(self._ledger.equity(last_close))
                    self._persist()
                    return {"action": "exit_stop", "side": side, "price": str(fill.price), "qty": abs(qty),
                            "reason": "gap" if gap else "stop"}

            # trailing from the completed bar extreme, BEFORE the bar's decisions (same order as run_backtest)
            stop = self._engine.trail_stop(side=side, stop=stop, high=bar_high, low=bar_low, atr=snap.atr)
            st["stop"] = str(stop)

            risk_state = _apply_risk(self._ledger.equity(last_close))

            # 2) opposite M15 confirmation
            if m15_pair is not None and self._settings.exit_on_opposite_m15:
                opp_score = m15_pair[1] if side == "LONG" else m15_pair[0]
                if opp_score >= float(self._cfg.scaling.confirmation_score):
                    dec = Decision(Action.EXIT, side=side, qty=abs(qty), reason="opposite")
                    fill = await self._execute(dec, None, now)
                    self._reset_position(now)
                    _apply_risk(self._ledger.equity(last_close), attempt_recovery=False)
                    self._persist()
                    return {"action": "exit_opposite", "side": side, "qty": abs(qty), "price": str(fill.price),
                            "score_m15": round(opp_score, 1)}

            # 3) add: the remaining half once price is in profit and M15 confirms
            if self._psm.state is PositionState.POSITION_50 and m15_pair is not None and self._risk.allows_add():
                m15_score = m15_pair[0] if side == "LONG" else m15_pair[1]
                avg = self._ledger.avg_price
                profit = ((last_close - avg) / avg * Decimal("100")) if side == "LONG" else (
                    (avg - last_close) / avg * Decimal("100"))
                minutes_since = self._minutes_since_open(now)
                distance_atr = (float(abs(last_close - avg) / snap.atr) if snap.atr > 0 else None)
                dec = self._engine.add(side=side, profit_pct=float(profit), m15_score=m15_score,
                                       adds_done=self._psm.adds_done, target=self._psm.target_qty,
                                       current_qty=abs(qty), minutes_since_entry=minutes_since,
                                       distance_atr=distance_atr)
                if dec.action is Action.ADD:
                    fill = await self._execute(dec, None, now)
                    be = self._engine.stop_after_add(side=side, avg_price=self._ledger.avg_price)
                    stop = max(stop, be) if side == "LONG" else min(stop, be)
                    st["stop"] = str(stop)
                    await _post_fill_risk(fill.price)
                    self._persist()
                    return {"action": "added", "side": side, "qty": dec.qty, "price": str(fill.price),
                            "avg": str(round(self._ledger.avg_price, 4)), "stop": str(stop),
                            "profit_pct": round(float(profit), 3)}

            st["stop"] = str(stop)
            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": str(stop), "equity": str(equity),
                    "risk_state": risk_state.value}

        # --- flat: risk gates -> cooldown -> entry
        risk_state = _apply_risk(self._ledger.equity(last_close))
        if not self._risk.allows_entry():
            self._persist()
            return {"action": "blocked", "reason": f"risk_state={self._risk.state.value}"}
        since_exit = self._minutes_since_exit(now)

        long_score = snap.long_score if (self._cfg.trading.allow_long and control.allow_long) else -1.0
        short_score = snap.short_score if (self._cfg.trading.allow_short and control.allow_short) else -1.0
        dec = self._engine.entry(long_score=long_score, short_score=short_score, price=last_close,
                                 atr=snap.atr, equity=equity, free_margin=self._ledger.free_margin(last_close),
                                 minutes_since_exit=since_exit,
                                 size_multiplier=self._risk.effective_size_multiplier(),
                                 size_cap=self._risk.size_cap(abs(int(self._ledger.qty)), self._settings.max_quantity))
        if dec.action is not Action.ENTER:
            self._persist()
            if dec.reason == "cooldown":
                return {"action": "cooldown"}
            if snap.atr <= 0:
                return {"action": "no_atr"}
            if dec.reason == "target<2":
                return {"action": "size_too_small"}
            return {"action": "no_signal", "long": round(snap.long_score, 1), "short": round(snap.short_score, 1)}
        fill = await self._execute(dec, None, now)
        st["stop"] = str(dec.stop_price)
        st["opened_at"] = now.isoformat()
        st["side"] = dec.side
        await _post_fill_risk(fill.price)
        self._persist()
        return {"action": "opened", "side": dec.side, "qty": dec.qty, "target": dec.target_qty,
                "entry": str(fill.price), "stop": str(dec.stop_price), "atr": str(snap.atr)}

    async def _m15_snapshot(self, now: datetime) -> SignalSnapshot | None:
        """M15 scores + M15 ATR from closed M15 candles (used when entry_timeframe == "M15")."""
        start = now - timedelta(minutes=15 * self._settings.m15_bars_window + 240)
        candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M15, start, now)
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.m15_min_bars:
            return None
        df15 = candles_to_frame(closed[-self._settings.m15_bars_window:])
        long_score, short_score = self._m15_score_fn(df15)
        atr_series = atr_indicator(df15["high"], df15["low"], df15["close"], 14)
        atr_last = atr_series.iloc[-1]
        atr_value = Decimal(str(round(float(atr_last), 4))) if pd.notna(atr_last) else Decimal("0")
        return SignalSnapshot(long_score=long_score, short_score=short_score, atr=atr_value)

    async def _m15_scores(self, now: datetime) -> tuple[float, float] | None:
        """(LONG, SHORT) M15 confirmation scores; None if not enough closed M15 bars."""
        start = now - timedelta(minutes=15 * self._settings.m15_bars_window + 240)
        candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M15, start, now)
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.m15_min_bars:
            return None
        df15 = candles_to_frame(closed[-self._settings.m15_bars_window:])
        return self._m15_score_fn(df15)

    async def run_forever(self, *, iterations: int | None = None, sleep_seconds: float = 30.0) -> None:
        i = 0
        while iterations is None or i < iterations:
            try:
                report = await self.run_once()
                log_event(self._logger, "paper.loop", **report)
            except Exception as exc:  # noqa: BLE001 - fail-closed: any error blocks new risk
                self._kill.trip(f"loop_error: {exc!r}")
                log_event(self._logger, "paper.loop.error", error=repr(exc))
            i += 1
            if iterations is None or i < iterations:
                await asyncio.sleep(sleep_seconds)

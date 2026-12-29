"""LIVE trading loop (Phase 6A.3) on the Unified Trading Core.

The loop owns no trading rules: TradeDecisionEngine / PortfolioLedger / PositionStateMachine /
RiskStateMachine decide and account; the LiveExecutionAdapter (order_state + live_adapter) talks to the venue.
Modes: LIVE_SHADOW (decisions only), SANDBOX (orders to the test venue), LIVE (blocked unless HATS_LIVE_CONFIRM=YES).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from hats.app.control import ControlFile, ControlState
from hats.app.paper_loop import (
    LoopSettings,
    SignalSnapshot,
    candles_to_frame,
    default_m15_scores,
    default_signal_fn,
)
from hats.broker.base import Broker, BrokerUnavailableError, LiveTradingDisabled
from hats.broker.paper import DEFAULT_COMMISSION_RATE
from hats.core.clock import Clock
from hats.core.config import AppConfig
from hats.core.models import OrderType, Side, Timeframe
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
from hats.execution.live_adapter import ExecutionMode, LiveExecutionAdapter, parse_mode
from hats.execution.order_state import OrderState, OrderTracker
from hats.indicators import atr as atr_indicator
from hats.risk import KillSwitch

STATE_SCHEMA = 3


@dataclass(frozen=True)
class LiveSettings:
    symbol: str = "IMOEXF"
    mode: str = "LIVE_SHADOW"
    starting_equity: Decimal = Decimal("400000")
    bars_window: int = 240
    min_bars: int = 60
    max_quantity: int = 20
    cooldown_minutes: int = 60
    add_min_profit_pct: float = 0.25
    m15_bars_window: int = 96
    m15_min_bars: int = 20
    tick_stop: bool = True  # close if the live last price crosses the stop between bars
    max_data_age_min: float = 15.0  # stale closed bars -> no new risk
    max_go_age_min: float = 60.0  # stale / unknown initial margin -> no risk increase
    max_account_age_min: float = 5.0  # stale account reconciliation -> no new risk
    protective_stop: bool = True


class LiveLoop:
    def __init__(self, *, cfg: AppConfig, broker: Broker, clock: Clock, settings: LiveSettings | None = None,
                 store: Any | None = None, signal_fn: Callable[[pd.DataFrame], SignalSnapshot] | None = None,
                 m15_score_fn: Callable[[pd.DataFrame], tuple[float, float]] | None = None,
                 state_path: str | Path | None = None, control_path: str | Path | None = None,
                 logger: logging.Logger | None = None, env: dict[str, str] | None = None) -> None:
        self._cfg = cfg
        self._broker = broker
        self._store = store
        self._clock = clock
        self._settings = settings or LiveSettings()
        self._mode: ExecutionMode = parse_mode(self._settings.mode)
        if self._mode is ExecutionMode.LIVE and not self._adapter_gate(env):
            raise LiveTradingDisabled("LIVE mode requires HATS_LIVE_CONFIRM=YES")
        self._signal_fn = signal_fn or default_signal_fn
        self._m15_fn = m15_score_fn or default_m15_scores
        self._state_path = Path(state_path) if state_path else None
        self._control = ControlFile(control_path) if control_path else None
        self._logger = logger or logging.getLogger("hats.live")
        self._kill = KillSwitch()
        self._adapter = LiveExecutionAdapter(broker, store, mode=self._mode, symbol=self._settings.symbol, env=env)
        self._core_cfg = self._build_core_cfg(None)
        self._engine = TradeDecisionEngine(self._core_cfg)
        self._ledger = PortfolioLedger(self._core_cfg, starting_equity=self._settings.starting_equity)
        self._psm = PositionStateMachine()
        self._risk = RiskStateMachine(max_dd_pct=float(cfg.risk.max_drawdown_pct),
                                      max_day_pct=float(cfg.risk.max_daily_loss_pct),
                                      max_week_pct=float(cfg.risk.max_weekly_loss_pct))
        self._trackers: dict[str, OrderTracker] = {}
        self._fills: list[FillEvent] = []
        self._decisions: list[dict[str, str]] = []
        self._seq = 0
        self._state: dict[str, Any] = self._default_state()
        self._load_state()

    @staticmethod
    def _adapter_gate(env: dict[str, str] | None) -> bool:
        from hats.execution.live_adapter import live_gate_open

        return live_gate_open(env)

    # ------------------------------------------------------------- config
    def _build_core_cfg(self, go: Decimal | None) -> CoreConfig:
        s = self._settings
        return CoreConfig(
            point_value=Decimal("10"), commission_rate=DEFAULT_COMMISSION_RATE,
            starting_equity=s.starting_equity, go_per_contract=go if go and go > 0 else None,
            risk_pct_total=float(self._cfg.risk.max_trade_risk_pct), max_quantity=s.max_quantity,
            stop_atr=float(self._cfg.risk.stop_loss_atr), trail_atr=float(self._cfg.risk.trailing_stop_atr),
            entry_score=float(self._cfg.scaling.entry_score),
            confirmation_score=float(self._cfg.scaling.confirmation_score),
            add_min_profit_pct=s.add_min_profit_pct, max_adds=int(self._cfg.scaling.max_initial_adds),
            cooldown_minutes=float(s.cooldown_minutes),
        )

    # ------------------------------------------------------------- state
    def _default_state(self) -> dict[str, Any]:
        start = str(self._settings.starting_equity)
        return {"schema": STATE_SCHEMA, "mode": self._mode.value, "ledger": None, "psm": None, "stop": None,
                "side": "", "opened_at": None, "last_exit": None, "day": None, "week": None,
                "day_start_equity": start, "week_start_equity": start, "peak_equity": start,
                "orders": {}, "protective": None, "go_value": None, "go_checked_at": None,
                "reconcile_required": False, "cycles": 0, "last_broker_sync": None}

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            loaded = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(loaded, dict) or loaded.get("schema") != STATE_SCHEMA:
            return
        self._state.update(loaded)
        if isinstance(loaded.get("ledger"), dict):
            self._ledger.restore(loaded["ledger"])
        if isinstance(loaded.get("psm"), dict):
            self._psm.restore(loaded["psm"])
        if isinstance(loaded.get("risk"), dict):
            self._risk.restore(loaded["risk"])
        raw_orders = loaded.get("orders", {})
        if isinstance(raw_orders, dict):
            self._trackers = {str(k): OrderTracker.from_dict(v) for k, v in raw_orders.items()
                              if isinstance(v, dict)}

    def _persist(self) -> None:
        st = self._state
        st["ledger"] = self._ledger.to_dict()
        st["psm"] = self._psm.to_dict()
        st["risk_state"] = self._risk.state.value
        st["risk"] = self._risk.to_dict()
        st["orders"] = {k: t.to_dict() for k, t in self._trackers.items()}
        payload = json.dumps(st, ensure_ascii=False, indent=2)
        if self._state_path is not None:
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(self._state_path)  # atomic replace

    # ------------------------------------------------------------- helpers
    def snapshot(self, price: Decimal | None = None) -> dict[str, str]:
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
            for k in ("unrealized", "funding", "cash", "equity", "used_margin", "free_margin"):
                out[k] = fin[k]
        return out

    @property
    def ledger(self) -> PortfolioLedger:
        return self._ledger

    @property
    def fills(self) -> list[FillEvent]:
        return list(self._fills)

    @property
    def decisions(self) -> list[dict[str, str]]:
        return list(self._decisions)

    @property
    def trackers(self) -> dict[str, OrderTracker]:
        return dict(self._trackers)

    def _score_decisions(self, dec: Decision, phase: str, now: datetime) -> None:
        self._decisions.append({"ts": now.isoformat(), "phase": phase, "action": dec.action.value,
                                "side": dec.side, "qty": str(dec.qty), "reason": dec.reason})

    def _minutes(self, ts: str | None, now: datetime) -> float | None:
        if not ts:
            return None
        try:
            return (now - datetime.fromisoformat(ts)).total_seconds() / 60.0
        except ValueError:
            return None

    # ------------------------------------------------------------- execution
    def _apply_fill(self, fill: FillEvent) -> None:
        self._ledger.apply_fill(fill)
        self._psm.on_fill(fill, self._ledger)
        if not any(f.fill_id == fill.fill_id for f in self._fills):
            self._fills.append(fill)

    def _assert_no_flip(self, decision: Decision) -> None:
        if decision.action is Action.EXIT and abs(int(self._ledger.qty)) != decision.qty:
            raise RuntimeError(f"exit qty {decision.qty} != position {self._ledger.qty}: possible flip")

    async def _send(self, decision: Decision, purpose: str, now: datetime,
                    price: Decimal | None = None) -> OrderTracker:
        self._assert_no_flip(decision)
        if price is not None:
            # mock venue: a stop exit is executed at the stop level (exchange stop-order semantics);
            # real T-Invest stop-order support is NOT verified in this phase (LIVE stays blocked).
            setter = getattr(self._broker, "set_price", None)
            if callable(setter):
                setter(self._settings.symbol, price)
        self._seq += 1
        cid = f"{self._settings.symbol}|{purpose}|{now.strftime('%Y%m%dT%H%M%S')}|{self._seq}"
        tracker = OrderTracker(client_order_id=cid, purpose=purpose, side=decision.side, qty=decision.qty,
                               created_at=now, created_ts=now.isoformat())
        self._trackers[cid] = tracker
        self._psm.on_decision(decision)
        order_side = Side.BUY if (decision.side == "LONG") != (decision.action is Action.EXIT) else Side.SELL
        res = await self._adapter.submit(tracker, side=order_side, order_type=OrderType.MARKET, price=None, ts=now)
        self._tracker_outcome(tracker, res.error, res.new_fills)
        return tracker

    def _repair_psm_after_terminal(self, tracker: OrderTracker) -> None:
        """After a terminal order the PSM must match the ledger (partial fill + cancel, reject, expiry)."""
        if not tracker.is_terminal:
            return
        if self._psm.state not in (PositionState.ENTRY_PENDING, PositionState.ADD_PENDING,
                                   PositionState.EXIT_PENDING):
            return
        qty = abs(int(self._ledger.qty))
        self._psm.pending = None
        if qty == 0:
            self._psm.state = PositionState.FLAT
            self._psm.adds_done = 0
            self._psm.target_qty = 0
            return
        self._psm.state = (PositionState.POSITION_100
                           if self._psm.target_qty > 0 and qty >= self._psm.target_qty
                           else PositionState.POSITION_50)

    def _tracker_outcome(self, tracker: OrderTracker, error: str, new_fills: list[FillEvent]) -> None:
        for f in new_fills:
            self._apply_fill(f)
        if tracker.is_terminal:
            self._repair_psm_after_terminal(tracker)
        if error:
            tracker.anomalies.append(error)

    async def _sync_trackers(self, now: datetime) -> None:
        for tracker in list(self._trackers.values()):
            if tracker.is_terminal:
                continue
            if tracker.state.value in ("CREATED",):
                continue
            res = await self._adapter.sync(tracker, now)
            if res.error:
                tracker.anomalies.append(res.error)
            for f in res.new_fills:
                self._apply_fill(f)
            if tracker.is_terminal:
                self._repair_psm_after_terminal(tracker)
        for tracker in list(self._trackers.values()):
            if tracker.is_terminal:
                self._repair_psm_after_terminal(tracker)

    def _unresolved(self) -> bool:
        return any(not t.is_terminal and t.state.value in ("UNKNOWN", "SUBMITTING")
                   for t in self._trackers.values())

    # ------------------------------------------------------------- protective stop
    def _protective_sync(self) -> None:
        prot = self._state.get("protective")
        qty = abs(int(self._ledger.qty))
        if qty == 0:
            if isinstance(prot, dict):
                prot["state"] = "CANCELLED"
                self._state["protective"] = prot
            return
        stop = self._state.get("stop")
        if not self._settings.protective_stop or stop is None:
            return
        if not isinstance(prot, dict) or prot.get("state") != "ACTIVE":
            self._state["protective"] = {"state": "ACTIVE", "qty": qty, "stop": str(stop),
                                         "side": self._state.get("side", ""),
                                         "cid": f"prot|{self._settings.symbol}|{self._seq}", "broker_id": ""}
        else:
            prot["qty"] = qty
            prot["stop"] = str(stop)
        prot = self._state.get("protective")  # re-read: record may have just been created ACTIVE
        if qty != 0 and (not isinstance(prot, dict) or prot.get("state") != "ACTIVE"):
            self._risk.set_restriction("PROTECTIVE_MISSING", "no active protective stop")
        else:
            self._risk.clear_restriction("PROTECTIVE_MISSING")

    # ------------------------------------------------------------- loop
    async def run_once(self) -> dict[str, Any]:
        st = self._state
        st["cycles"] = int(st.get("cycles", 0)) + 1
        now = self._clock.now()
        self._seq += 1

        # 1) market data: closed bars only + freshness
        start = now - timedelta(minutes=5 * self._settings.bars_window + 120)
        try:
            candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M5, start, now)
        except BrokerUnavailableError as exc:
            self._risk.set_restriction("BROKER_UNAVAILABLE", str(exc), ts=now)
            self._persist()
            return {"action": "broker_unavailable", "error": str(exc)}
        self._risk.clear_restriction("BROKER_UNAVAILABLE")
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.min_bars:
            self._persist()
            return {"action": "no_data", "bars": len(closed)}
        bar = closed[-1]
        data_age_min = (now - (bar.open_time + timedelta(minutes=5))).total_seconds() / 60.0
        fresh = data_age_min <= self._settings.max_data_age_min

        df = candles_to_frame(closed[-self._settings.bars_window:])
        snap = self._signal_fn(df)
        m15_pair = await self._m15_scores(now)

        # 2) instrument / GO freshness
        try:
            instrument = await self._broker.get_instrument(self._settings.symbol)
        except BrokerUnavailableError:
            instrument = None
        go = None if instrument is None else instrument.initial_margin_buy
        if go is not None and go > 0:
            st["go_value"] = str(go)
            st["go_checked_at"] = now.isoformat()
        go_age = self._minutes(st.get("go_checked_at"), now)
        go_ok = bool(go is not None and go > 0 and go_age is not None and go_age <= self._settings.max_go_age_min)
        core_cfg = self._build_core_cfg(go if go_ok else None)
        if instrument is not None:
            core_cfg = replace(core_cfg, point_value=instrument.point_value)
        self._engine = TradeDecisionEngine(core_cfg)
        self._ledger.cfg = core_cfg

        # 3) broker reconciliation: positions, orders, fills
        try:
            positions = await self._broker.get_positions()
        except BrokerUnavailableError as exc:
            self._persist()
            return {"action": "broker_unavailable", "error": str(exc)}
        pos_row = next((p for p in positions if p.symbol == self._settings.symbol), None)
        broker_qty = int(pos_row.quantity) if pos_row is not None else 0
        await self._sync_trackers(now)
        if broker_qty != int(self._ledger.qty):
            st["reconcile_required"] = True
            self._risk.set_restriction("RECONCILE_REQUIRED", "ledger/broker mismatch", ts=now)
            self._risk.set_restriction("LEDGER_MISMATCH", "ledger/broker mismatch", ts=now)
        else:
            st["reconcile_required"] = False
            self._risk.clear_restriction("RECONCILE_REQUIRED")
            self._risk.clear_restriction("LEDGER_MISMATCH")
            self._risk.confirm_reconciliation()
        if st.get("reconcile_required"):
            self._persist()
            return {"action": "reconcile_required", "broker_qty": broker_qty, "ledger_qty": int(self._ledger.qty)}
        st["last_broker_sync"] = now.isoformat()
        if self._unresolved():
            self._risk.set_restriction("UNRESOLVED_ORDER", "order state unknown", ts=now)
            self._persist()
            return {"action": "order_unresolved"}
        self._risk.clear_restriction("UNRESOLVED_ORDER")
        if not fresh:
            self._risk.set_restriction("STALE_DATA", f"age {data_age_min:.1f} min", ts=now)
            self._persist()
            return {"action": "stale_data", "age_min": round(data_age_min, 2)}
        self._risk.clear_restriction("STALE_DATA")
        if go_ok:
            self._risk.clear_restriction("GO_UNKNOWN")
        else:
            self._risk.set_restriction("GO_UNKNOWN", "initial margin unknown/stale", ts=now)

        # 4) risk state
        bar_close = Decimal(str(bar.close))
        bar_open = Decimal(str(bar.open))
        bar_high = Decimal(str(bar.high))
        bar_low = Decimal(str(bar.low))
        equity = self._ledger.equity(bar_close)
        control = self._control.read() if self._control is not None else ControlState()
        emergency = control.emergency_close or self._kill.tripped

        def _apply_risk(eq_now: Decimal, *, attempt_recovery: bool = True) -> RiskState:
            """Evaluate risk on ACTUAL market equity (never on an assumed stop price)."""
            self._refresh_anchors(now, eq_now)
            st_r = self._risk.evaluate(equity=eq_now, peak=Decimal(str(st["peak_equity"])),
                                       day_start=Decimal(str(st["day_start_equity"])),
                                       week_start=Decimal(str(st["week_start_equity"])), emergency=emergency, ts=now)
            if attempt_recovery and st_r in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
                st_r = self._risk.request_automatic_recovery(
                    now, conditions_ok=not self._risk.has_critical_restriction())
            return st_r

        async def _post_fill_risk() -> None:
            try:
                mark = await self._broker.get_last_price(self._settings.symbol)
            except BrokerUnavailableError:
                # Preserve the confirmed fill/trackers even when the quote feed
                # fails after order execution. Block new risk until data recover.
                self._risk.set_restriction("BROKER_UNAVAILABLE", "post-fill quote unavailable", ts=now)
                mark = self._fills[-1].price if self._fills else bar_close
            _apply_risk(self._ledger.equity(mark), attempt_recovery=False)

        qty = int(self._ledger.qty)

        if qty != 0 and (control.emergency_close or control.state == "STOP" or self._kill.tripped):
            side = "LONG" if qty > 0 else "SHORT"
            dec = Decision(Action.EXIT, side=side, qty=abs(qty), reason="emergency_close")
            await self._send(dec, "EXIT", now)
            self._after_close(now)
            _apply_risk(self._ledger.equity(bar_close))
            self._persist()
            return {"action": "emergency_exit", "side": side, "qty": abs(qty)}
        if qty == 0 and (control.state in ("PAUSE", "STOP") or control.emergency_close or self._kill.tripped):
            self._persist()
            return {"action": "paused", "control": control.state}

        if qty != 0:
            side = "LONG" if qty > 0 else "SHORT"
            st["side"] = side
            stop = self._current_stop(side, bar_close, snap.atr)
            hit = bar_low <= stop if side == "LONG" else bar_high >= stop
            if self._settings.tick_stop:
                try:
                    last = await self._broker.get_last_price(self._settings.symbol)
                    hit = hit or (last <= stop if side == "LONG" else last >= stop)
                except BrokerUnavailableError:
                    pass
            if hit:
                gap = (bar_open <= stop) if side == "LONG" else (bar_open >= stop)
                px = bar_open if gap else stop
                dec = self._engine.exit_on_stop(side=side, price=px, stop=stop, qty=abs(qty))
                if dec.action is Action.EXIT:
                    await self._send(dec, "EXIT", now, price=px)
                    self._after_close(now)
                    _apply_risk(self._ledger.equity(bar_close))
                    self._persist()
                    return {"action": "exit_stop", "side": side, "price": str(px), "qty": abs(qty)}
            stop = self._engine.trail_stop(side=side, stop=stop, high=bar_high, low=bar_low, atr=snap.atr)
            st["stop"] = str(stop)
            self._protective_sync()

            risk_state = _apply_risk(self._ledger.equity(bar_close))

            if m15_pair is not None:
                opp = m15_pair[1] if side == "LONG" else m15_pair[0]
                if opp >= float(self._cfg.scaling.confirmation_score):
                    dec = Decision(Action.EXIT, side=side, qty=abs(qty), reason="opposite")
                    await self._send(dec, "EXIT", now)
                    self._after_close(now)
                    _apply_risk(self._ledger.equity(bar_close), attempt_recovery=False)
                    self._persist()
                    return {"action": "exit_opposite", "side": side, "qty": abs(qty)}
                if self._psm.state is PositionState.POSITION_50 and self._risk.allows_add():
                    m15_score = m15_pair[0] if side == "LONG" else m15_pair[1]
                    avg = self._ledger.avg_price
                    profit = float(((bar_close - avg) / avg * Decimal("100")) if side == "LONG" else
                                   ((avg - bar_close) / avg * Decimal("100")))
                    dec = self._engine.add(side=side, profit_pct=profit, m15_score=m15_score,
                                           adds_done=self._psm.adds_done, target=self._psm.target_qty,
                                           current_qty=abs(qty),
                                           minutes_since_entry=self._minutes(st.get("opened_at"), now),
                                           distance_atr=float(abs(bar_close - avg) / snap.atr) if snap.atr > 0 else None)
                    if dec.action is Action.ADD:
                        if not go_ok:
                            self._persist()
                            return {"action": "blocked", "reason": "go_unknown"}
                        await self._send(dec, "ADD", now)
                        if self._ledger.qty != 0:
                            be = self._engine.stop_after_add(side=side, avg_price=self._ledger.avg_price)
                            cur = Decimal(str(st["stop"]))
                            st["stop"] = str(max(cur, be) if side == "LONG" else min(cur, be))
                            self._protective_sync()
                        await _post_fill_risk()
                        self._persist()
                        return {"action": "added", "side": side, "qty": dec.qty}
            self._persist()
            return {"action": "hold", "side": side, "qty": abs(qty), "stop": st["stop"], "equity": str(equity),
                    "risk_state": risk_state.value}

        # 5) flat: risk must be evaluated before the entry gate
        _apply_risk(self._ledger.equity(bar_close))
        if not go_ok:
            self._persist()
            return {"action": "blocked", "reason": "go_unknown"}
        if not self._risk.allows_entry():
            self._persist()
            return {"action": "blocked", "reason": f"risk_state={self._risk.state.value}"}
        long_s = snap.long_score if (self._cfg.trading.allow_long and control.allow_long) else -1.0
        short_s = snap.short_score if (self._cfg.trading.allow_short and control.allow_short) else -1.0
        dec = self._engine.entry(long_score=long_s, short_score=short_s, price=bar_close, atr=snap.atr,
                                 equity=equity, free_margin=self._ledger.free_margin(bar_close),
                                 minutes_since_exit=self._minutes(st.get("last_exit"), now),
                                 size_multiplier=self._risk.effective_size_multiplier(),
                                 size_cap=self._risk.size_cap(abs(int(self._ledger.qty)), self._settings.max_quantity))
        self._score_decisions(dec, "entry", now)
        if dec.action is not Action.ENTER:
            self._persist()
            if dec.reason == "cooldown":
                return {"action": "cooldown"}
            if snap.atr <= 0:
                return {"action": "no_atr"}
            if dec.reason == "target<2":
                return {"action": "size_too_small"}
            return {"action": "no_signal", "long": round(snap.long_score, 1), "short": round(snap.short_score, 1)}
        if self._mode is ExecutionMode.LIVE_SHADOW:
            self._persist()
            return {"action": "shadow_signal", "side": dec.side, "qty": dec.qty, "target": dec.target_qty}
        tracker = await self._send(dec, "ENTRY", now)
        if tracker.state is OrderState.UNKNOWN or tracker.state is OrderState.SUBMITTING:
            self._persist()
            return {"action": "order_unresolved", "qty": dec.qty}
        st["stop"] = str(dec.stop_price)
        st["opened_at"] = now.isoformat()
        st["side"] = dec.side
        self._protective_sync()
        await _post_fill_risk()
        self._persist()
        return {"action": "opened", "side": dec.side, "qty": dec.qty, "target": dec.target_qty,
                "stop": str(dec.stop_price)}

    # ------------------------------------------------------------- pieces
    def _after_close(self, now: datetime) -> None:
        st = self._state
        st["stop"] = None
        st["side"] = ""
        st["opened_at"] = None
        st["last_exit"] = now.isoformat()
        self._protective_sync()

    def _current_stop(self, side: str, price: Decimal, atr: Decimal) -> Decimal:
        raw = self._state.get("stop")
        if isinstance(raw, str) and raw:
            return Decimal(raw)
        stop = self._engine.initial_stop(side=side, price=price, atr=atr if atr > 0 else Decimal("0.01"))
        self._state["stop"] = str(stop)
        return stop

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
        st["peak_equity"] = str(max(Decimal(str(st.get("peak_equity", equity))), equity))

    async def _m15_scores(self, now: datetime) -> tuple[float, float] | None:
        start = now - timedelta(minutes=15 * self._settings.m15_bars_window + 240)
        try:
            candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M15, start, now)
        except BrokerUnavailableError:
            return None
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.m15_min_bars:
            return None
        df15 = candles_to_frame(closed[-self._settings.m15_bars_window:])
        return self._m15_fn(df15)

    async def reconcile(self) -> dict[str, Any]:
        """Manual reconciliation: adopt the broker position and lift the block."""
        positions = await self._broker.get_positions()
        pos_row = next((p for p in positions if p.symbol == self._settings.symbol), None)
        broker_qty = int(pos_row.quantity) if pos_row is not None else 0
        if broker_qty == 0 or pos_row is None:
            self._ledger.qty = 0
            self._ledger.avg_price = Decimal("0")
            self._psm.state = PositionState.FLAT
        else:
            self._ledger.qty = broker_qty
            self._ledger.avg_price = pos_row.avg_price
            self._psm.state = PositionState.POSITION_50
            self._state["side"] = "LONG" if broker_qty > 0 else "SHORT"
        self._state["reconcile_required"] = False
        self._persist()
        return {"action": "reconciled", "broker_qty": broker_qty, "ledger_qty": int(self._ledger.qty)}

    def __str__(self) -> str:  # pragma: no cover - diagnostics
        return f"LiveLoop(mode={self._mode.value}, qty={self._ledger.qty}, psm={self._psm.state.value})"


__all__ = ["LiveLoop", "LiveSettings", "LoopSettings", "SignalSnapshot", "atr_indicator"]

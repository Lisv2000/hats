"""PAPER trading loop: closed M5 candles -> signals -> risk -> paper orders -> stop -> JSON state.

Design notes:
- Signals are computed on CLOSED candles only (the last bar in the feed must be complete).
- Only the paper broker is used; no LIVE path exists in this module.
- Stop state (entry/stop/extreme) and equity anchors (day/week/peak) persist in a JSON file,
  so a restart resumes the same protection instead of opening a duplicate position.
- Any unexpected exception trips the kill switch: new entries are blocked until reset.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from hats.app.control import ControlFile, ControlState
from hats.broker.paper import DEFAULT_COMMISSION_RATE, PaperBroker
from hats.core.clock import Clock
from hats.core.config import AppConfig
from hats.core.logging import log_event
from hats.core.models import Candle, OrderRequest, OrderType, Side, Timeframe
from hats.execution.stop_manager import (
    StopState,
    breakeven_stop,
    initial_stop,
    stop_distance,
    trailing_stop,
)
from hats.indicators import atr as atr_indicator
from hats.risk import KillSwitch, RiskLimits, RiskManager, RiskState
from hats.storage.store import StateStore
from hats.strategy import (
    WEIGHTS_M5,
    WEIGHTS_M15,
    component_signals,
    evaluate_add,
    opposite_confirmation,
    plan_scaled_entry,
    score_series,
)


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


def _stop_to_dict(st: StopState) -> dict[str, str]:
    return {"side": st.side, "entry_price": str(st.entry_price), "stop_price": str(st.stop_price),
            "atr_at_entry": str(st.atr_at_entry), "extreme_price": str(st.extreme_price)}


def _stop_from_dict(d: dict[str, str]) -> StopState:
    return StopState(d["side"], Decimal(d["entry_price"]), Decimal(d["stop_price"]),
                     Decimal(d["atr_at_entry"]), Decimal(d["extreme_price"]))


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
        self._risk = RiskManager(RiskLimits.from_config(cfg.risk), self._kill)
        self._state: dict[str, Any] = self._default_state()
        self._load_state()

    # ------------------------------------------------------------- state
    def _default_state(self) -> dict[str, Any]:
        start = str(self._settings.starting_equity)
        return {"stop": None, "last_exit": None, "day": None, "week": None, "day_start_equity": start,
                "week_start_equity": start, "peak_equity": start, "cycles": 0,
                "target_qty": 0, "adds_done": 0, "opened_at": None}

    def _load_state(self) -> None:
        if self._state_path is not None and self._state_path.exists():
            try:
                loaded = json.loads(self._state_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._state.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass

    def _save_state(self) -> None:
        if self._state_path is not None:
            self._state_path.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _refresh_risk_state(self, now: datetime, equity: Decimal) -> RiskState:
        st = self._state
        today = now.date().isoformat()
        iso = now.isocalendar()
        week = f"{iso[0]}-{iso[1]:02d}"
        if st.get("day") != today:
            st["day"] = today
            st["day_start_equity"] = str(equity)
        if st.get("week") != week:
            st["week"] = week
            st["week_start_equity"] = str(equity)
        peak = max(Decimal(str(st.get("peak_equity", equity))), equity)
        st["peak_equity"] = str(peak)
        return RiskState(equity=equity, day_start_equity=Decimal(str(st["day_start_equity"])),
                         week_start_equity=Decimal(str(st["week_start_equity"])), peak_equity=peak)

    def _in_cooldown(self, now: datetime) -> bool:
        last = self._state.get("last_exit")
        if not last:
            return False
        try:
            last_dt = datetime.fromisoformat(str(last))
        except ValueError:
            return False
        return now - last_dt < timedelta(minutes=self._settings.cooldown_minutes)

    # ------------------------------------------------------------- loop
    async def run_once(self) -> dict[str, Any]:
        st = self._state
        st["cycles"] = int(st.get("cycles", 0)) + 1
        now = self._clock.now()
        start = now - timedelta(minutes=5 * self._settings.bars_window + 120)
        candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M5, start, now)
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.min_bars:
            self._save_state()
            return {"action": "no_data", "bars": len(closed)}

        df = candles_to_frame(closed[-self._settings.bars_window:])
        snap = self._signal_fn(df)
        if self._settings.entry_timeframe.upper() == "M15":
            m15_snapshot = await self._m15_snapshot(now)
            if m15_snapshot is None:
                self._save_state()
                return {"action": "no_data", "bars": len(closed), "timeframe": "M15"}
            snap = m15_snapshot
        positions = await self._broker.get_positions()
        qty = Decimal("0")
        realized = Decimal("0")
        for p in positions:
            realized += p.realized_pnl
            if p.symbol == self._settings.symbol:
                qty = p.quantity
        equity = self._settings.starting_equity + realized
        risk_state = self._refresh_risk_state(now, equity)
        self._store.add_equity(now, equity, "paper_loop")
        last_close = Decimal(str(closed[-1].close))
        control = self._control.read() if self._control is not None else ControlState()

        if qty != 0 and (control.emergency_close or control.state == "STOP"):
            side_c = "LONG" if qty > 0 else "SHORT"
            await self._close_position(side_c, qty)
            st["stop"] = None
            st["adds_done"] = 0
            st["target_qty"] = 0
            st["opened_at"] = None
            st["last_exit"] = now.isoformat()
            self._save_state()
            return {"action": "emergency_exit", "side": side_c, "qty": abs(int(qty)),
                    "price": str(last_close),
                    "reason": "emergency_close" if control.emergency_close else "stop_state"}
        if qty == 0 and (control.state in ("PAUSE", "STOP") or control.emergency_close):
            self._save_state()
            return {"action": "paused", "control": control.state}

        if qty != 0:
            side = "LONG" if qty > 0 else "SHORT"
            raw_stop = st.get("stop")
            atr_floor = snap.atr if snap.atr > 0 else Decimal("0.01")
            if isinstance(raw_stop, dict):
                stop_state = _stop_from_dict(raw_stop)
            else:
                stop_state = initial_stop(side=side, entry_price=last_close, atr=atr_floor,
                                          atr_mult=self._cfg.risk.stop_loss_atr)
            bar = closed[-1]
            bar_open = Decimal(str(bar.open))
            bar_low = Decimal(str(bar.low))
            bar_high = Decimal(str(bar.high))
            hit = (side == "LONG" and bar_low <= stop_state.stop_price) or (
                side == "SHORT" and bar_high >= stop_state.stop_price)
            if hit:
                # stop order fill: at the stop price; if the bar opened beyond the stop -> gap fill at open
                if side == "LONG":
                    exit_px = bar_open if bar_open <= stop_state.stop_price else stop_state.stop_price
                else:
                    exit_px = bar_open if bar_open >= stop_state.stop_price else stop_state.stop_price
                await self._close_position(side, qty, price=exit_px)
                st["stop"] = None
                st["last_exit"] = now.isoformat()
                st["adds_done"] = 0
                st["target_qty"] = 0
                st["opened_at"] = None
                self._save_state()
                return {"action": "exit_stop", "side": side, "price": str(exit_px), "qty": abs(int(qty))}

            # --- выход по противоположному подтверждению M15
            m15_pair: tuple[float, float] | None
            if self._settings.entry_timeframe.upper() == "M15":
                m15_pair = (snap.long_score, snap.short_score)
            else:
                m15_pair = await self._m15_scores(now)
            if m15_pair is not None and self._settings.exit_on_opposite_m15:
                opposite = "SHORT" if side == "LONG" else "LONG"
                opp_score = m15_pair[1] if side == "LONG" else m15_pair[0]
                if opposite_confirmation(side, opposite, opp_score,
                                         float(self._cfg.scaling.confirmation_score)):
                    await self._close_position(side, qty)
                    st["stop"] = None
                    st["last_exit"] = now.isoformat()
                    st["adds_done"] = 0
                    st["target_qty"] = 0
                    st["opened_at"] = None
                    self._save_state()
                    return {"action": "exit_opposite", "side": side, "qty": abs(int(qty)),
                            "score_m15": round(opp_score, 1)}
            # --- dobор: цена в плюсе > 0.25% -> вторая часть и стоп в безубыток
            pos_row = next((p for p in positions if p.symbol == self._settings.symbol), None)
            avg_entry = pos_row.avg_price if pos_row is not None and pos_row.avg_price > 0 else last_close
            if side == "LONG":
                profit_pct = float((last_close - avg_entry) / avg_entry * Decimal("100"))
            else:
                profit_pct = float((avg_entry - last_close) / avg_entry * Decimal("100"))
            adds_done = int(st.get("adds_done", 0))
            add_qty = int(st.get("target_qty", 0)) - abs(int(qty))
            m15_score: float | None = None
            if adds_done < self._cfg.scaling.max_initial_adds and add_qty > 0 and m15_pair is not None:
                m15_score = m15_pair[0] if side == "LONG" else m15_pair[1]
            minutes_since = 0.0
            opened_at = st.get("opened_at")
            if opened_at:
                try:
                    minutes_since = max((now - datetime.fromisoformat(str(opened_at))).total_seconds() / 60.0, 0.0)
                except ValueError:
                    minutes_since = 0.0
            timeout_min = self._settings.add_confirm_timeout_min or 10**6
            max_dist = (self._settings.add_max_distance_atr if self._settings.add_max_distance_atr is not None
                        else 1e9)
            distance_atr = float(abs(last_close - avg_entry) / snap.atr) if snap.atr > 0 else 1e9
            add_decision = evaluate_add(
                entry_side=side, first_side=side, score_m15=m15_score,
                pnl_after_costs=profit_pct - 0.05, minutes_since_entry=minutes_since,
                distance_atr=distance_atr, adds_done=adds_done,
                confirmation_score=float(self._cfg.scaling.confirmation_score),
                timeout_min=timeout_min, max_add_distance_atr=max_dist,
                max_initial_adds=self._cfg.scaling.max_initial_adds,
                profit_pct=profit_pct, min_profit_pct=self._settings.add_min_profit_pct,
            )
            if add_decision.allowed and add_qty > 0:
                add_order = await self._broker.place_order(OrderRequest(
                    client_order_id=f"add-{uuid.uuid4().hex}", symbol=self._settings.symbol,
                    side=Side.BUY if side == "LONG" else Side.SELL, order_type=OrderType.MARKET,
                    quantity=add_qty))
                add_fills = self._store.fills_for_order(add_order.order_id)
                fill_px = add_fills[-1].price if add_fills else last_close
                total_qty = Decimal(abs(int(qty)) + add_qty)
                avg_new = (avg_entry * abs(qty) + fill_px * Decimal(add_qty)) / total_qty
                be_price = breakeven_stop(side=side, avg_entry=avg_new,
                                          commission_rate=DEFAULT_COMMISSION_RATE)
                new_stop = max(stop_state.stop_price, be_price) if side == "LONG" else min(
                    stop_state.stop_price, be_price)
                stop_state = StopState(side, avg_new, new_stop, stop_state.atr_at_entry,
                                       stop_state.extreme_price)
                st["stop"] = _stop_to_dict(stop_state)
                st["adds_done"] = adds_done + 1
                self._save_state()
                return {"action": "added", "side": side, "qty": add_qty, "price": str(fill_px),
                        "avg": str(round(avg_new, 4)), "stop": str(new_stop),
                        "profit_pct": round(profit_pct, 3)}

            if snap.atr > 0:
                stop_state = trailing_stop(stop_state, last_close, snap.atr, self._cfg.risk.trailing_stop_atr)
            st["stop"] = _stop_to_dict(stop_state)
            self._save_state()
            return {"action": "hold", "side": side, "qty": int(qty), "stop": str(stop_state.stop_price),
                    "equity": str(equity)}

        allowed = self._risk.check_limits(risk_state)
        if not allowed.allowed:
            self._save_state()
            return {"action": "blocked", "reason": allowed.reason}
        if self._in_cooldown(now):
            self._save_state()
            return {"action": "cooldown"}

        entry_score = float(self._cfg.scaling.entry_score)
        long_ok = snap.long_score >= entry_score and self._cfg.trading.allow_long and control.allow_long
        short_ok = snap.short_score >= entry_score and self._cfg.trading.allow_short and control.allow_short
        if not (long_ok or short_ok):
            self._save_state()
            return {"action": "no_signal", "long": round(snap.long_score, 1), "short": round(snap.short_score, 1)}
        side = "LONG" if (long_ok and snap.long_score >= snap.short_score) else "SHORT"
        if snap.atr <= 0:
            self._save_state()
            return {"action": "no_atr"}
        instrument = await self._broker.get_instrument(self._settings.symbol)
        preview = initial_stop(side=side, entry_price=last_close, atr=snap.atr,
                               atr_mult=self._cfg.risk.stop_loss_atr)
        # size the FULL target at max_trade_risk_pct (1%); the first half therefore carries ~0.5%
        sizing = self._risk.size_position(state=risk_state, stop_distance=stop_distance(preview),
                                          point_value=instrument.point_value, first_entry=False,
                                          max_quantity=self._settings.max_quantity,
                                          free_margin=risk_state.equity,
                                          go_per_contract=instrument.initial_margin_buy)
        if sizing.quantity <= 0:
            self._save_state()
            return {"action": "no_size", "reason": sizing.capped_by or "zero"}
        plan = plan_scaled_entry(sizing.quantity, self._cfg.scaling.first_entry_pct,
                                 self._cfg.scaling.second_entry_pct)
        if plan.skipped:
            self._save_state()
            return {"action": "size_too_small", "target": sizing.quantity}
        order = await self._broker.place_order(OrderRequest(
            client_order_id=f"entry-{uuid.uuid4().hex}", symbol=self._settings.symbol,
            side=Side.BUY if side == "LONG" else Side.SELL, order_type=OrderType.MARKET,
            quantity=plan.first))
        fills = self._store.fills_for_order(order.order_id)
        entry_price = fills[-1].price if fills else last_close
        stop_state = initial_stop(side=side, entry_price=entry_price, atr=snap.atr,
                                  atr_mult=self._cfg.risk.stop_loss_atr)
        st["stop"] = _stop_to_dict(stop_state)
        st["target_qty"] = plan.target
        st["adds_done"] = 0
        st["opened_at"] = now.isoformat()
        self._save_state()
        return {"action": "opened", "side": side, "qty": plan.first, "target": plan.target,
                "entry": str(entry_price), "stop": str(stop_state.stop_price), "atr": str(snap.atr)}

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

    async def _m15_score(self, now: datetime, side: str) -> float | None:
        """Latest M15 confirmation score for `side`; None if not enough closed M15 bars."""
        start = now - timedelta(minutes=15 * self._settings.m15_bars_window + 240)
        candles = await self._broker.get_candles(self._settings.symbol, Timeframe.M15, start, now)
        closed = sorted((c for c in candles if c.is_complete), key=lambda c: c.open_time)
        if len(closed) < self._settings.m15_min_bars:
            return None
        df15 = candles_to_frame(closed[-self._settings.m15_bars_window:])
        long_score, short_score = self._m15_score_fn(df15)
        return long_score if side == "LONG" else short_score

    async def _close_position(self, side: str, qty: Decimal, price: Decimal | None = None) -> None:
        if price is not None:
            self._broker.set_price(self._settings.symbol, price)
        await self._broker.place_order(OrderRequest(
            client_order_id=f"exit-{uuid.uuid4().hex}", symbol=self._settings.symbol,
            side=Side.SELL if side == "LONG" else Side.BUY, order_type=OrderType.MARKET,
            quantity=abs(int(qty))))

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

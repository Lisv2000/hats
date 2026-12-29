"""Unified trading core (Phase 6A): decision engine, portfolio ledger, state machines, fill adapters.

Rules:
- Signals are evaluated on a closed bar; execution happens on the NEXT bar (never on the signal bar close).
- Positions change ONLY after a FillEvent (ledger.apply_fill is the single mutation point).
- Trailing stop uses the bar's extreme and is applied AFTER the bar where it was computed (no retroactive stop).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class PositionState(StrEnum):
    FLAT = "FLAT"
    ENTRY_PENDING = "ENTRY_PENDING"
    POSITION_50 = "POSITION_50"
    ADD_PENDING = "ADD_PENDING"
    POSITION_100 = "POSITION_100"
    EXIT_PENDING = "EXIT_PENDING"


class RiskState(StrEnum):
    NORMAL = "NORMAL"
    RESTRICTED = "RESTRICTED"
    HALT = "HALT"
    EMERGENCY = "EMERGENCY"


class Action(StrEnum):
    ENTER = "ENTER"
    ADD = "ADD"
    EXIT = "EXIT"
    HOLD = "HOLD"


@dataclass(frozen=True)
class Bar:
    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class Decision:
    action: Action
    side: str = ""  # LONG | SHORT
    qty: int = 0
    reason: str = ""
    stop_price: Decimal | None = None
    target_qty: int = 0


@dataclass(frozen=True)
class FillEvent:
    ts: datetime
    side: str
    action: Action
    qty: int
    price: Decimal
    fee: Decimal
    kind: str = "FULL"  # FULL | PARTIAL | CANCEL
    fill_id: str = ""


@dataclass(frozen=True)
class CoreConfig:
    point_value: Decimal = Decimal("10")
    commission_rate: Decimal = Decimal("0.00025")
    starting_equity: Decimal = Decimal("400000")
    go_per_contract: Decimal | None = None
    margin_buffer: float = 1.25
    risk_pct_total: float = 1.0  # full target risk; first half therefore ~0.5%
    max_quantity: int = 20
    stop_atr: float = 1.5
    trail_atr: float = 2.0
    entry_score: float = 65.0
    confirmation_score: float = 75.0
    add_min_profit_pct: float = 0.25
    max_adds: int = 1
    cooldown_minutes: float = 0.0
    add_confirm_timeout_min: float | None = None  # None -> gate disabled
    add_max_distance_atr: float | None = None  # None -> gate disabled


@dataclass
class PortfolioLedger:
    cfg: CoreConfig
    starting_equity: Decimal = Decimal("400000")
    qty: int = 0
    avg_price: Decimal = Decimal("0")
    realized: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    funding: Decimal = Decimal("0")
    processed: set[str] = field(default_factory=set)

    def apply_fill(self, fill: FillEvent) -> None:
        """The only place where position/money state changes (idempotent by fill_id)."""
        if fill.fill_id:
            if fill.fill_id in self.processed:
                return
            self.processed.add(fill.fill_id)
        if fill.action in (Action.ENTER, Action.ADD):
            direction_sign = 1 if fill.side == "LONG" else -1
        else:  # EXIT closes the position
            direction_sign = -1 if fill.side == "LONG" else 1
        signed = direction_sign * fill.qty
        prev_qty, prev_avg = self.qty, self.avg_price
        new_qty = prev_qty + signed
        if prev_qty == 0 or (prev_qty > 0) == (signed > 0):
            if new_qty != 0:
                self.avg_price = (abs(prev_qty) * prev_avg + abs(signed) * fill.price) / Decimal(abs(new_qty))
        else:
            closing = min(abs(prev_qty), abs(signed))
            direction = Decimal("1") if prev_qty > 0 else Decimal("-1")
            self.realized += (fill.price - prev_avg) * Decimal(closing) * self.cfg.point_value * direction
            if new_qty == 0:
                self.avg_price = Decimal("0")
            elif abs(signed) > abs(prev_qty):
                self.avg_price = fill.price
        self.qty = new_qty
        self.fees += fill.fee

    def unrealized(self, price: Decimal) -> Decimal:
        if self.qty == 0:
            return Decimal("0")
        sign = Decimal("1") if self.qty > 0 else Decimal("-1")
        return (price - self.avg_price) * Decimal(abs(self.qty)) * self.cfg.point_value * sign

    def equity(self, price: Decimal) -> Decimal:
        return self.starting_equity + self.realized + self.unrealized(price) - self.fees - self.funding

    def used_margin(self) -> Decimal:
        if self.cfg.go_per_contract is None:
            return Decimal("0")
        return Decimal(abs(self.qty)) * self.cfg.go_per_contract

    def free_margin(self, price: Decimal) -> Decimal:
        return self.equity(price) - self.used_margin()

    def financials(self, price: Decimal) -> dict[str, str]:
        """Full money snapshot at `price`: realized/unrealized/fees/funding/cash/equity/margins."""
        unreal = self.unrealized(price)
        cash = self.starting_equity + self.realized - self.fees - self.funding
        eq = cash + unreal
        used = self.used_margin()
        return {"qty": str(self.qty), "avg_price": str(self.avg_price), "realized": str(self.realized),
                "unrealized": str(unreal), "fees": str(self.fees), "funding": str(self.funding),
                "cash": str(cash), "equity": str(eq), "used_margin": str(used),
                "free_margin": str(eq - used)}

    def to_dict(self) -> dict[str, object]:
        return {"qty": self.qty, "avg_price": str(self.avg_price), "realized": str(self.realized),
                "fees": str(self.fees), "funding": str(self.funding),
                "starting_equity": str(self.starting_equity), "processed": sorted(self.processed)[-200:]}

    def restore(self, data: Mapping[str, object]) -> None:
        self.qty = int(str(data.get("qty", 0)))
        self.avg_price = Decimal(str(data.get("avg_price", "0")))
        self.realized = Decimal(str(data.get("realized", "0")))
        self.fees = Decimal(str(data.get("fees", "0")))
        self.funding = Decimal(str(data.get("funding", "0")))
        self.starting_equity = Decimal(str(data.get("starting_equity", self.starting_equity)))
        raw = data.get("processed", [])
        self.processed = {str(x) for x in raw} if isinstance(raw, list) else set()

    def add_funding(self, amount: Decimal) -> None:
        self.funding += amount


@dataclass
class PositionStateMachine:
    state: PositionState = PositionState.FLAT
    pending: Decision | None = None
    filled_qty: int = 0
    resume_state: PositionState = PositionState.FLAT
    adds_done: int = 0
    target_qty: int = 0

    _PENDING = {Action.ENTER: PositionState.ENTRY_PENDING, Action.ADD: PositionState.ADD_PENDING,
                Action.EXIT: PositionState.EXIT_PENDING}

    def on_decision(self, decision: Decision) -> PositionState:
        if decision.action is Action.HOLD or decision.qty <= 0:
            return self.state
        self.resume_state = self.state
        self.pending = decision
        self.filled_qty = 0
        self.state = self._PENDING[decision.action]
        return self.state

    def on_cancel(self) -> PositionState:
        self.pending = None
        self.state = self.resume_state
        return self.state

    def on_fill(self, fill: FillEvent, ledger: PortfolioLedger) -> PositionState:
        self.filled_qty += fill.qty
        if fill.action is Action.ENTER:
            if ledger.qty != 0 and self.filled_qty >= (self.pending.qty if self.pending else fill.qty):
                self.state = PositionState.POSITION_50
                self.target_qty = self.pending.target_qty if self.pending else fill.qty * 2
                self.pending = None
        elif fill.action is Action.ADD:
            if self.filled_qty >= (self.pending.qty if self.pending else fill.qty):
                self.state = PositionState.POSITION_100
                self.adds_done += 1
                self.pending = None
        elif fill.action is Action.EXIT and ledger.qty == 0:
            self.state = PositionState.FLAT
            self.adds_done = 0
            self.target_qty = 0
            self.pending = None
        return self.state

    def to_dict(self) -> dict[str, object]:
        return {"state": self.state.value, "adds_done": self.adds_done, "target_qty": self.target_qty,
                "filled_qty": self.filled_qty, "resume_state": self.resume_state.value}

    def restore(self, data: Mapping[str, object]) -> None:
        self.state = PositionState(str(data.get("state", PositionState.FLAT.value)))
        self.adds_done = int(str(data.get("adds_done", 0)))
        self.target_qty = int(str(data.get("target_qty", 0)))
        self.filled_qty = int(str(data.get("filled_qty", 0)))
        self.resume_state = PositionState(str(data.get("resume_state", PositionState.FLAT.value)))
        self.pending = None


@dataclass
class RiskStateMachine:
    state: RiskState = RiskState.NORMAL
    max_dd_pct: float = 10.0
    max_day_pct: float = 2.0
    max_week_pct: float = 5.0

    def evaluate(self, *, equity: Decimal, peak: Decimal, day_start: Decimal, week_start: Decimal,
                 emergency: bool = False) -> RiskState:
        if emergency:
            self.state = RiskState.EMERGENCY
            return self.state
        dd = float((peak - equity) / peak * 100) if peak > 0 else 0.0
        day_loss = float((day_start - equity) / day_start * 100) if day_start > 0 else 0.0
        week_loss = float((week_start - equity) / week_start * 100) if week_start > 0 else 0.0
        if dd >= self.max_dd_pct or week_loss >= self.max_week_pct:
            self.state = RiskState.HALT
        elif day_loss >= self.max_day_pct or dd >= self.max_dd_pct / 2:
            self.state = RiskState.RESTRICTED
        else:
            self.state = RiskState.NORMAL
        return self.state

    def to_dict(self) -> dict[str, object]:
        return {"state": self.state.value, "max_dd_pct": self.max_dd_pct, "max_day_pct": self.max_day_pct,
                "max_week_pct": self.max_week_pct}

    def restore(self, data: Mapping[str, object]) -> None:
        self.state = RiskState(str(data.get("state", RiskState.NORMAL.value)))

    def allows_new_risk(self) -> bool:
        return self.state is RiskState.NORMAL

    def allows_exit(self) -> bool:
        return True


class TradeDecisionEngine:
    """Stateless decisions shared by BACKTEST and PAPER (sizing, entries, adds, exits)."""

    def __init__(self, cfg: CoreConfig) -> None:
        self.cfg = cfg

    def size_target(self, *, equity: Decimal, free_margin: Decimal, stop_distance: Decimal) -> int:
        if equity <= 0 or stop_distance <= 0:
            return 0
        budget = equity * Decimal(str(self.cfg.risk_pct_total)) / Decimal("100")
        per_contract = stop_distance * self.cfg.point_value
        if per_contract <= 0:
            return 0
        qty = min(int(budget // per_contract), self.cfg.max_quantity)
        if self.cfg.go_per_contract is not None and self.cfg.go_per_contract > 0:
            cap = int(free_margin // (self.cfg.go_per_contract * Decimal(str(self.cfg.margin_buffer))))
            qty = min(qty, max(cap, 0))
        return max(qty, 0)

    def entry(self, *, long_score: float, short_score: float, price: Decimal, atr: Decimal,
              equity: Decimal, free_margin: Decimal,
              minutes_since_exit: float | None = None) -> Decision:
        if (self.cfg.cooldown_minutes > 0 and minutes_since_exit is not None
                and minutes_since_exit < self.cfg.cooldown_minutes):
            return Decision(Action.HOLD, reason="cooldown")
        side = ""
        if long_score >= self.cfg.entry_score and (short_score < self.cfg.entry_score or long_score >= short_score):
            side = "LONG"
        elif short_score >= self.cfg.entry_score:
            side = "SHORT"
        if not side or atr <= 0:
            return Decision(Action.HOLD, reason="no signal")
        stop_dist = atr * Decimal(str(self.cfg.stop_atr))
        target = self.size_target(equity=equity, free_margin=free_margin, stop_distance=stop_dist)
        if target < 2:
            return Decision(Action.HOLD, reason="target<2")
        first = target // 2
        stop = self.initial_stop(side=side, price=price, atr=atr)
        return Decision(Action.ENTER, side=side, qty=first, reason="signal", stop_price=stop, target_qty=target)

    def initial_stop(self, *, side: str, price: Decimal, atr: Decimal) -> Decimal:
        dist = atr * Decimal(str(self.cfg.stop_atr))
        return price - dist if side == "LONG" else price + dist

    def trail_stop(self, *, side: str, stop: Decimal, high: Decimal, low: Decimal, atr: Decimal) -> Decimal:
        """ATR trailing from the completed bar extreme; never widens the stop."""
        if atr <= 0:
            return stop
        band = atr * Decimal(str(self.cfg.trail_atr))
        if side == "LONG":
            cand = high - band
            return cand if cand > stop else stop
        cand = low + band
        return cand if cand < stop else stop

    def add(self, *, side: str, profit_pct: float, m15_score: float, adds_done: int, target: int,
            current_qty: int, minutes_since_entry: float | None = None,
            distance_atr: float | None = None) -> Decision:
        if adds_done >= self.cfg.max_adds:
            return Decision(Action.HOLD, reason="max_adds")
        if (self.cfg.add_confirm_timeout_min is not None and minutes_since_entry is not None
                and minutes_since_entry > self.cfg.add_confirm_timeout_min):
            return Decision(Action.HOLD, reason="add_timeout")
        if (self.cfg.add_max_distance_atr is not None and distance_atr is not None
                and distance_atr > self.cfg.add_max_distance_atr):
            return Decision(Action.HOLD, reason="add_distance")
        if profit_pct <= self.cfg.add_min_profit_pct:
            return Decision(Action.HOLD, reason="profit<min")
        if m15_score < self.cfg.confirmation_score:
            return Decision(Action.HOLD, reason="m15<conf")
        qty = target - current_qty
        if qty <= 0:
            return Decision(Action.HOLD, reason="no remainder")
        return Decision(Action.ADD, side=side, qty=qty, reason="add")

    def stop_after_add(self, *, side: str, avg_price: Decimal) -> Decimal:
        """Breakeven stop for the combined position (covers both commissions)."""
        rate = self.cfg.commission_rate * 2
        return avg_price * (Decimal("1") + rate) if side == "LONG" else avg_price * (Decimal("1") - rate)

    def exit_on_stop(self, *, side: str, price: Decimal, stop: Decimal, qty: int) -> Decision:
        hit = price <= stop if side == "LONG" else price >= stop
        if hit and qty > 0:
            return Decision(Action.EXIT, side=side, qty=abs(qty), reason="stop")
        return Decision(Action.HOLD, reason="hold")


class HistoricalFillAdapter:
    """Deterministic fill: next bar open (no same-bar close), commission on notional."""

    def __init__(self, cfg: CoreConfig, *, slippage_ticks: int = 0, tick: Decimal = Decimal("0.5")) -> None:
        self.cfg = cfg
        self.slippage_ticks = slippage_ticks
        self.tick = tick

    def _slip(self, decision: Decision) -> Decimal:
        if self.slippage_ticks <= 0:
            return Decimal("0")
        s = self.tick * Decimal(self.slippage_ticks)
        if decision.action is Action.EXIT:
            return -s if decision.side == "LONG" else s
        return s if decision.side == "LONG" else -s

    def fee(self, price: Decimal, qty: int) -> Decimal:
        return (price * self.cfg.point_value * Decimal(qty) * self.cfg.commission_rate).quantize(Decimal("0.01"))

    def fill(self, decision: Decision, bar: Bar, ts: datetime) -> FillEvent:
        price = bar.open + self._slip(decision)
        return FillEvent(ts, decision.side, decision.action, decision.qty, price, self.fee(price, decision.qty),
                         "FULL", f"{ts.isoformat()}|{decision.action.value}|{decision.side}|{decision.qty}|{price}")

    def fill_at(self, decision: Decision, price: Decimal, ts: datetime, kind: str = "FULL") -> FillEvent:
        price = price + self._slip(decision)
        return FillEvent(ts, decision.side, decision.action, decision.qty, price, self.fee(price, decision.qty),
                         kind, f"{ts.isoformat()}|{decision.action.value}|{decision.side}|{decision.qty}|{price}")


class PaperFillAdapter(HistoricalFillAdapter):
    """Paper execution: market price + adverse slippage (ticks)."""

    def __init__(self, cfg: CoreConfig, *, slippage_ticks: int = 1, tick: Decimal = Decimal("0.5")) -> None:
        super().__init__(cfg)
        self.slippage_ticks = slippage_ticks
        self.tick = tick

    def fill(self, decision: Decision, bar: Bar, ts: datetime) -> FillEvent:
        price = bar.open + self._slip(decision)
        return FillEvent(ts, decision.side, decision.action, decision.qty, price, self.fee(price, decision.qty),
                         "FULL", f"{ts.isoformat()}|{decision.action.value}|{decision.side}|{decision.qty}|{price}")

"""Independent RiskManager: has priority over the strategy (RISK_POLICY)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hats.core.config import RiskConfig
from hats.risk.kill_switch import KillSwitch
from hats.risk.sizing import SizingResult, calculate_position_size, risk_amount


@dataclass(frozen=True)
class RiskLimits:
    max_trade_risk_pct: float = 1.0
    first_entry_risk_pct: float = 0.5
    overnight_stress_risk_pct: float = 0.5
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_drawdown_pct: float = 10.0
    stop_loss_atr: float = 1.5
    trailing_stop_atr: float = 2.0

    @classmethod
    def from_config(cls, cfg: RiskConfig) -> RiskLimits:
        return cls(
            max_trade_risk_pct=cfg.max_trade_risk_pct,
            first_entry_risk_pct=cfg.first_entry_risk_pct,
            overnight_stress_risk_pct=cfg.overnight_stress_risk_pct,
            max_daily_loss_pct=cfg.max_daily_loss_pct,
            max_weekly_loss_pct=cfg.max_weekly_loss_pct,
            max_drawdown_pct=cfg.max_drawdown_pct,
            stop_loss_atr=cfg.stop_loss_atr,
            trailing_stop_atr=cfg.trailing_stop_atr,
        )


@dataclass(frozen=True)
class RiskState:
    equity: Decimal
    day_start_equity: Decimal
    week_start_equity: Decimal
    peak_equity: Decimal

    def daily_loss_pct(self) -> float:
        if self.day_start_equity <= 0:
            return 0.0
        return float((self.day_start_equity - self.equity) / self.day_start_equity * Decimal("100"))

    def weekly_loss_pct(self) -> float:
        if self.week_start_equity <= 0:
            return 0.0
        return float((self.week_start_equity - self.equity) / self.week_start_equity * Decimal("100"))

    def drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return float((self.peak_equity - self.equity) / self.peak_equity * Decimal("100"))


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str


class RiskManager:
    def __init__(self, limits: RiskLimits, kill_switch: KillSwitch | None = None) -> None:
        self.limits = limits
        self.kill_switch = kill_switch or KillSwitch()

    # -------------------------------------------------------------- limits
    def check_limits(self, state: RiskState) -> RiskDecision:
        allowed, reason = self.kill_switch.check()
        if not allowed:
            return RiskDecision(False, reason)
        if state.daily_loss_pct() >= self.limits.max_daily_loss_pct:
            return RiskDecision(False, f"daily loss {state.daily_loss_pct():.2f}% >= {self.limits.max_daily_loss_pct}%")
        if state.weekly_loss_pct() >= self.limits.max_weekly_loss_pct:
            return RiskDecision(False, f"weekly loss {state.weekly_loss_pct():.2f}% >= {self.limits.max_weekly_loss_pct}%")
        if state.drawdown_pct() >= self.limits.max_drawdown_pct:
            return RiskDecision(False, f"drawdown {state.drawdown_pct():.2f}% >= {self.limits.max_drawdown_pct}%")
        return RiskDecision(True, "ok")

    def risk_pct_for(self, *, first_entry: bool) -> float:
        return self.limits.first_entry_risk_pct if first_entry else self.limits.max_trade_risk_pct

    def check_trade_risk(self, *, risk_rub: Decimal, equity: Decimal, first_entry: bool = True) -> RiskDecision:
        if equity <= 0:
            return RiskDecision(False, "non-positive equity")
        limit_pct = self.risk_pct_for(first_entry=first_entry)
        used_pct = float(risk_rub / equity * Decimal("100"))
        if used_pct > limit_pct + 1e-9:
            return RiskDecision(False, f"trade risk {used_pct:.2f}% > {limit_pct}%")
        return RiskDecision(True, "ok")

    # -------------------------------------------------------------- sizing
    def size_position(
        self,
        *,
        state: RiskState,
        stop_distance: Decimal,
        point_value: Decimal,
        first_entry: bool = True,
        costs_per_contract: Decimal = Decimal("0"),
        free_margin: Decimal | None = None,
        go_per_contract: Decimal | None = None,
        margin_buffer: float = 1.25,
        liquidity_max: int | None = None,
        max_quantity: int | None = None,
    ) -> SizingResult:
        decision = self.check_limits(state)
        if not decision.allowed:
            return SizingResult(0, Decimal("0"), Decimal("0"), 0, capped_by=decision.reason)
        return calculate_position_size(
            equity=state.equity,
            risk_pct=self.risk_pct_for(first_entry=first_entry),
            stop_distance=stop_distance,
            point_value=point_value,
            costs_per_contract=costs_per_contract,
            free_margin=free_margin,
            go_per_contract=go_per_contract,
            margin_buffer=margin_buffer,
            liquidity_max=liquidity_max,
            max_quantity=max_quantity,
        )

    # --------------------------------------------------------- verification
    def verify_total_risk(
        self,
        *,
        state: RiskState,
        total_quantity: int,
        stop_distance: Decimal,
        point_value: Decimal,
        costs_per_contract: Decimal = Decimal("0"),
    ) -> RiskDecision:
        """After the add, the combined cash risk of both parts must stay within the limit."""
        risk_rub = risk_amount(total_quantity, stop_distance, point_value, costs_per_contract)
        return self.check_trade_risk(risk_rub=risk_rub, equity=state.equity, first_entry=False)

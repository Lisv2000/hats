"""Configuration model, YAML loader and fail-closed LIVE gate."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from hats.core.models import Timeframe

TradingMode = Literal["RESEARCH", "BACKTEST", "REPLAY", "PAPER", "SANDBOX", "PORTFOLIO", "LIVE"]

LIVE_CONFIRM_ENV = "HATS_LIVE_CONFIRM"
LIVE_CONFIRM_PHRASE = "I_UNDERSTAND_LIVE_TRADING"

_TRUTHY = {"1", "true", "yes", "on"}


class ConfigError(ValueError):
    """Raised when configuration is invalid or violates the LIVE gate."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TradingConfig(_Section):
    mode: TradingMode = "PAPER"
    live_enabled: bool = False
    instrument: str = "IMOEXF"
    exchange: str = "MOEX"
    allow_long: bool = True
    allow_short: bool = True


class TimeframesConfig(_Section):
    entry: Timeframe = Timeframe.M5
    confirmation: Timeframe = Timeframe.M15
    overnight: Timeframe = Timeframe.H1
    global_filters: tuple[Timeframe, ...] = (Timeframe.H4, Timeframe.D1)


class ScalingConfig(_Section):
    first_entry_pct: int = 50
    second_entry_pct: int = 50
    entry_score: int = 65
    confirmation_score: int = 75
    confirmation_timeout_min: int = 30
    max_add_distance_atr: float = 1.5
    allow_losing_position_add: bool = False
    max_initial_adds: int = 1
    min_target_contracts: int = 2

    @field_validator("first_entry_pct", "second_entry_pct")
    @classmethod
    def _pct_range(cls, v: int) -> int:
        if not 0 < v <= 100:
            raise ValueError("percent must be in (0, 100]")
        return v


class RiskConfig(_Section):
    max_trade_risk_pct: float = 1.0
    first_entry_risk_pct: float = 0.5
    overnight_stress_risk_pct: float = 0.5
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_drawdown_pct: float = 10.0
    stop_loss_atr: float = 1.5
    trailing_stop_atr: float = 2.0

    @field_validator(
        "max_trade_risk_pct",
        "first_entry_risk_pct",
        "overnight_stress_risk_pct",
        "max_daily_loss_pct",
        "max_weekly_loss_pct",
        "max_drawdown_pct",
    )
    @classmethod
    def _risk_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("risk limit must be positive")
        return v


class OvernightConfig(_Section):
    enabled: bool = True
    partial_threshold: int = 60
    full_threshold: int = 80
    first_check_minutes: int = 30
    final_check_minutes: int = 5
    weekend_enabled: bool = False
    max_restore_per_day: int = 1
    max_restore_per_cycle: int = 1


class AdaptiveConfig(_Section):
    enabled: bool = True
    auto_apply_live_parameters: bool = False
    walk_forward_enabled: bool = True


class ExecutionConfig(_Section):
    reconciliation_required: bool = True
    reject_stale_market_data: bool = True
    prevent_duplicate_orders: bool = True


class AppConfig(_Section):
    trading: TradingConfig
    timeframes: TimeframesConfig
    scaling: ScalingConfig
    risk: RiskConfig
    overnight: OvernightConfig
    adaptive: AdaptiveConfig
    execution: ExecutionConfig

    def version(self) -> str:
        """Stable short hash of the effective configuration."""
        payload = self.model_dump_json()
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def is_live(self) -> bool:
        return self.trading.mode == "LIVE"


@dataclass(frozen=True)
class Secrets:
    """Runtime secrets. Never logged; repr hides the token."""

    token: str | None = field(default=None, repr=False)
    account_id: str | None = None

    def __repr__(self) -> str:
        return f"Secrets(token={'<set>' if self.token else None}, account_id={self.account_id!r})"


def load_secrets(env: Mapping[str, str] | None = None) -> Secrets:
    merged: Mapping[str, str] = os.environ if env is None else env
    token = merged.get("T_INVEST_TOKEN", "").strip() or None
    account_id = merged.get("T_INVEST_ACCOUNT_ID", "").strip() or None
    return Secrets(token=token, account_id=account_id)


def live_gate_ok(cfg: AppConfig, env: Mapping[str, str] | None = None) -> bool:
    """Return True only if LIVE mode is fully and explicitly authorised."""
    merged: Mapping[str, str] = os.environ if env is None else env
    if cfg.trading.mode != "LIVE" or not cfg.trading.live_enabled:
        return False
    return merged.get(LIVE_CONFIRM_ENV, "").strip() == LIVE_CONFIRM_PHRASE


def load_config(path: str | Path, env: Mapping[str, str] | None = None) -> AppConfig:
    """Load YAML config, apply environment overrides and enforce the LIVE gate."""
    merged: Mapping[str, str] = os.environ if env is None else env
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config file not found: {p}")
    try:
        raw: Any = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:  # pragma: no cover - malformed YAML
        raise ConfigError(f"invalid YAML in {p}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")

    data: dict[str, Any] = dict(raw)
    trading: dict[str, Any] = dict(data.get("trading", {}))
    if "TRADING_MODE" in merged and merged["TRADING_MODE"].strip():
        trading["mode"] = merged["TRADING_MODE"].strip().upper()
    if "LIVE_TRADING_ENABLED" in merged and merged["LIVE_TRADING_ENABLED"].strip():
        trading["live_enabled"] = merged["LIVE_TRADING_ENABLED"].strip().lower() in _TRUTHY
    data["trading"] = trading

    try:
        cfg = AppConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid configuration: {exc}") from exc

    if cfg.trading.mode == "LIVE":
        if not cfg.trading.live_enabled:
            raise ConfigError("LIVE mode requires trading.live_enabled: true")
        if not live_gate_ok(cfg, merged):
            raise ConfigError(
                f"LIVE mode requires env {LIVE_CONFIRM_ENV}={LIVE_CONFIRM_PHRASE!r}; refusing to start"
            )
    return cfg

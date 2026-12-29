from __future__ import annotations

from pathlib import Path

import pytest

from hats.core.config import (
    LIVE_CONFIRM_ENV,
    LIVE_CONFIRM_PHRASE,
    ConfigError,
    live_gate_ok,
    load_config,
    load_secrets,
)
from hats.core.models import Timeframe

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "default.yaml"


def test_default_config_loads_paper() -> None:
    cfg = load_config(CONFIG_PATH, env={})
    assert cfg.trading.mode == "PAPER"
    assert cfg.trading.live_enabled is False
    assert cfg.trading.instrument == "IMOEXF"
    assert cfg.timeframes.entry is Timeframe.M5
    assert cfg.timeframes.confirmation is Timeframe.M15
    assert cfg.timeframes.overnight is Timeframe.H1
    assert cfg.timeframes.global_filters == (Timeframe.H4, Timeframe.D1)
    assert cfg.scaling.entry_score == 65
    assert cfg.scaling.confirmation_score == 75
    assert len(cfg.version()) == 16


def test_config_version_is_stable_and_sensitive(tmp_path: Path) -> None:
    cfg1 = load_config(CONFIG_PATH, env={})
    cfg2 = load_config(CONFIG_PATH, env={})
    assert cfg1.version() == cfg2.version()

    text = CONFIG_PATH.read_text(encoding="utf-8").replace("max_trade_risk_pct: 1.0", "max_trade_risk_pct: 0.9")
    alt = tmp_path / "alt.yaml"
    alt.write_text(text, encoding="utf-8")
    assert load_config(alt, env={}).version() != cfg1.version()


def test_env_mode_live_without_flag_is_rejected() -> None:
    with pytest.raises(ConfigError):
        load_config(CONFIG_PATH, env={"TRADING_MODE": "LIVE"})


def test_live_requires_confirmation_phrase() -> None:
    env = {"TRADING_MODE": "LIVE", "LIVE_TRADING_ENABLED": "true"}
    with pytest.raises(ConfigError):
        load_config(CONFIG_PATH, env=env)
    with pytest.raises(ConfigError):
        load_config(CONFIG_PATH, env={**env, LIVE_CONFIRM_ENV: "yes"})
    cfg = load_config(CONFIG_PATH, env={**env, LIVE_CONFIRM_ENV: LIVE_CONFIRM_PHRASE})
    assert cfg.is_live() is True
    assert live_gate_ok(cfg, {**env, LIVE_CONFIRM_ENV: LIVE_CONFIRM_PHRASE}) is True


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        CONFIG_PATH.read_text(encoding="utf-8").replace("  mode: PAPER", "  mode: PAPER\n  unknown_key: 1"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(bad, env={})


def test_invalid_percent_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        CONFIG_PATH.read_text(encoding="utf-8").replace("first_entry_pct: 50", "first_entry_pct: 0"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(bad, env={})


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml", env={})


def test_secrets_repr_hides_token() -> None:
    sec = load_secrets({"T_INVEST_TOKEN": "t.secret-value", "T_INVEST_ACCOUNT_ID": "123"})
    assert sec.token == "t.secret-value"
    assert "secret-value" not in repr(sec)
    assert sec.account_id == "123"

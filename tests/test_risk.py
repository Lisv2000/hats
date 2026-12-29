from __future__ import annotations

from decimal import Decimal

import pytest

from hats.core.config import RiskConfig
from hats.risk import (
    KillSwitch,
    RiskLimits,
    RiskManager,
    RiskState,
    calculate_position_size,
    risk_amount,
    risk_pct_of_equity,
)


def test_sizing_basic() -> None:
    res = calculate_position_size(
        equity=Decimal("400000"), risk_pct=0.5, stop_distance=Decimal("20"),
        point_value=Decimal("10"), costs_per_contract=Decimal("0"),
    )
    assert res.risk_budget == Decimal("2000")
    assert res.loss_per_contract == Decimal("200")
    assert res.raw_quantity == 10 and res.quantity == 10
    assert res.capped_by is None


def test_sizing_with_costs_and_caps() -> None:
    res = calculate_position_size(
        equity=Decimal("400000"), risk_pct=1.0, stop_distance=Decimal("20"),
        point_value=Decimal("10"), costs_per_contract=Decimal("10"),
    )
    assert res.loss_per_contract == Decimal("210")
    assert res.quantity == 19  # floor(4000/210)

    res2 = calculate_position_size(
        equity=Decimal("400000"), risk_pct=1.0, stop_distance=Decimal("20"),
        point_value=Decimal("10"), free_margin=Decimal("5000"),
        go_per_contract=Decimal("2000"), margin_buffer=1.25,
    )
    assert res2.quantity == 2 and res2.capped_by == "margin"

    res3 = calculate_position_size(
        equity=Decimal("400000"), risk_pct=1.0, stop_distance=Decimal("20"),
        point_value=Decimal("10"), liquidity_max=3, max_quantity=50,
    )
    assert res3.quantity == 3 and res3.capped_by == "liquidity"


def test_sizing_invalid_inputs() -> None:
    z = calculate_position_size(equity=Decimal("0"), risk_pct=1.0, stop_distance=Decimal("20"), point_value=Decimal("10"))
    assert z.quantity == 0 and z.capped_by == "equity"
    z2 = calculate_position_size(equity=Decimal("400000"), risk_pct=1.0, stop_distance=Decimal("0"), point_value=Decimal("10"))
    assert z2.quantity == 0


def test_risk_amount_and_pct() -> None:
    assert risk_amount(10, Decimal("20"), Decimal("10")) == Decimal("2000")
    assert risk_pct_of_equity(10, Decimal("20"), Decimal("10"), Decimal("400000")) == pytest.approx(0.5)


def _state(equity: str = "400000", day_start: str = "400000", week_start: str = "400000", peak: str = "400000") -> RiskState:
    return RiskState(Decimal(equity), Decimal(day_start), Decimal(week_start), Decimal(peak))


def test_limits_from_config() -> None:
    lim = RiskLimits.from_config(RiskConfig())
    assert lim.max_trade_risk_pct == 1.0 and lim.stop_loss_atr == 1.5 and lim.trailing_stop_atr == 2.0


def test_check_limits_daily_weekly_drawdown() -> None:
    rm = RiskManager(RiskLimits())
    assert rm.check_limits(_state()).allowed is True
    d = rm.check_limits(_state(equity="392000", day_start="400000"))
    assert d.allowed is False and "daily loss" in d.reason
    w = rm.check_limits(_state(equity="379000", day_start="379000", week_start="400000", peak="379000"))
    assert w.allowed is False and "weekly loss" in w.reason
    dd = rm.check_limits(_state(equity="359000", day_start="359000", week_start="359000", peak="400000"))
    assert dd.allowed is False and "drawdown" in dd.reason


def test_kill_switch_blocks_everything() -> None:
    ks = KillSwitch()
    rm = RiskManager(RiskLimits(), ks)
    ks.trip("stale market data")
    d = rm.check_limits(_state())
    assert d.allowed is False and "killswitch" in d.reason and "stale" in d.reason
    ks.reset()
    assert rm.check_limits(_state()).allowed is True


def test_check_trade_risk_first_vs_full() -> None:
    rm = RiskManager(RiskLimits())
    equity = Decimal("400000")
    assert rm.check_trade_risk(risk_rub=Decimal("2000"), equity=equity, first_entry=True).allowed is True
    assert rm.check_trade_risk(risk_rub=Decimal("2500"), equity=equity, first_entry=True).allowed is False
    assert rm.check_trade_risk(risk_rub=Decimal("2500"), equity=equity, first_entry=False).allowed is True
    assert rm.check_trade_risk(risk_rub=Decimal("5000"), equity=equity, first_entry=False).allowed is False


def test_size_position_uses_limits_and_killswitch() -> None:
    ks = KillSwitch()
    rm = RiskManager(RiskLimits(), ks)
    res = rm.size_position(state=_state(), stop_distance=Decimal("20"), point_value=Decimal("10"), first_entry=True)
    assert res.quantity == 10  # risk 0.5% of 400k = 2000 / 200
    ks.trip("test")
    blocked = rm.size_position(state=_state(), stop_distance=Decimal("20"), point_value=Decimal("10"), first_entry=True)
    assert blocked.quantity == 0 and blocked.capped_by is not None and "killswitch" in blocked.capped_by


def test_verify_total_risk_after_add() -> None:
    rm = RiskManager(RiskLimits())
    ok = rm.verify_total_risk(state=_state(), total_quantity=20, stop_distance=Decimal("20"), point_value=Decimal("10"))
    assert ok.allowed is True  # 20*200 = 4000 = 1% of 400k
    too_much = rm.verify_total_risk(state=_state(), total_quantity=30, stop_distance=Decimal("20"), point_value=Decimal("10"))
    assert too_much.allowed is False

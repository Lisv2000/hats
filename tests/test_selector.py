from __future__ import annotations

from typing import Any

import pytest

from hats.strategy.selector import (
    AddDecision,
    evaluate_add,
    evaluate_profit_add,
    opposite_confirmation,
    plan_scaled_entry,
)


def test_plan_scaled_entry_50_50() -> None:
    p = plan_scaled_entry(40)
    assert (p.first, p.second) == (20, 20)
    p = plan_scaled_entry(3)
    assert (p.first, p.second) == (1, 2)  # odd target: remainder to the second part
    p = plan_scaled_entry(1)
    assert p.skipped and p.first == 0 and p.second == 0
    p = plan_scaled_entry(2)
    assert (p.first, p.second) == (1, 1)


def test_plan_scaled_entry_custom_split() -> None:
    p = plan_scaled_entry(5, 30, 70)
    assert p.first == 1 and p.second == 4
    with pytest.raises(ValueError):
        plan_scaled_entry(10, 40, 40)


def _base_add(**kw: Any) -> AddDecision:
    params: dict[str, Any] = {
        "entry_side": "LONG",
        "first_side": "LONG",
        "score_m15": 80.0,
        "pnl_after_costs": 10.0,
        "minutes_since_entry": 5.0,
        "distance_atr": 0.5,
        "adds_done": 0,
    }
    params.update(kw)
    return evaluate_add(**params)


def test_evaluate_add_allows_confirmation() -> None:
    d = _base_add()
    assert d.allowed is True


@pytest.mark.parametrize(
    ("kwargs", "reason_part"),
    [
        ({"adds_done": 1}, "max_initial_adds"),
        ({"entry_side": "SHORT"}, "opposite side"),
        ({"score_m15": None}, "no M15 score"),
        ({"score_m15": 70.0}, "M15 score"),
        ({"minutes_since_entry": 45.0}, "timeout"),
        ({"pnl_after_costs": 0.0}, "not profitable"),
        ({"distance_atr": 2.0}, "distance"),
    ],
)
def test_evaluate_add_rejections(kwargs: dict, reason_part: str) -> None:
    d = _base_add(**kwargs)
    assert d.allowed is False
    assert reason_part in d.reason


def test_opposite_confirmation() -> None:
    assert opposite_confirmation("LONG", "SHORT", 80.0) is True
    assert opposite_confirmation("LONG", "SHORT", 70.0) is False
    assert opposite_confirmation("LONG", "SHORT", None) is False
    assert opposite_confirmation("LONG", "LONG", 90.0) is False


def test_evaluate_profit_add_rule() -> None:
    assert evaluate_profit_add(profit_pct=0.25, adds_done=0).allowed is False
    assert evaluate_profit_add(profit_pct=0.26, adds_done=0).allowed is True
    assert evaluate_profit_add(profit_pct=0.50, adds_done=1).allowed is False
    assert evaluate_profit_add(profit_pct=1.00, adds_done=0, max_initial_adds=2).allowed is True


def test_evaluate_add_requires_profit_pct() -> None:
    base: dict[str, Any] = {
        "entry_side": "LONG", "first_side": "LONG", "score_m15": 80.0, "pnl_after_costs": 100.0,
        "minutes_since_entry": 10.0, "distance_atr": 0.5, "adds_done": 0,
    }
    assert evaluate_add(**base, profit_pct=0.30).allowed is True
    assert evaluate_add(**base, profit_pct=0.20).allowed is False

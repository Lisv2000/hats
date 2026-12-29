from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from hats.overnight import (
    EventRisk,
    EventWindow,
    OvernightAction,
    compute_overnight_score,
    decide_overnight,
    funding_cost,
    funding_decision_ok,
    gap_pct,
    gap_stats,
    gap_stress_loss,
    has_critical_event,
    is_critical_gap,
)
from hats.overnight.manager import COMPONENT_WEIGHTS


def test_overnight_score_bounds() -> None:
    assert compute_overnight_score(dict.fromkeys(COMPONENT_WEIGHTS, 1.0)) == 100.0
    assert compute_overnight_score({}) == 0.0
    half = compute_overnight_score(dict.fromkeys(COMPONENT_WEIGHTS, 0.5))
    assert half == 50.0
    clamped = compute_overnight_score(dict.fromkeys(COMPONENT_WEIGHTS, 2.0))
    assert clamped == 100.0


def test_decide_overnight_thresholds() -> None:
    d_close = decide_overnight(59.9, current_lots=40, target_lots=40)
    assert d_close.action is OvernightAction.CLOSE and d_close.lots == 0

    d_half = decide_overnight(70.0, current_lots=40, target_lots=40)
    assert d_half.action is OvernightAction.HALF and d_half.lots == 20

    d_half_small = decide_overnight(65.0, current_lots=10, target_lots=40)
    assert d_half_small.lots == 10  # cap is 20, current only 10

    d_full = decide_overnight(85.0, current_lots=30, target_lots=40)
    assert d_full.action is OvernightAction.FULL and d_full.lots == 30  # never increases


def test_gap_helpers() -> None:
    g = gap_pct(Decimal("2200"), Decimal("2168"))
    assert g == pytest.approx(1.476, abs=1e-3)
    stats = gap_stats([-1.0, 0.5, 2.0, -3.0, 0.1])
    assert stats["n"] == 5.0
    assert stats["worst"] == -3.0
    assert stats["p95"] >= 2.0 - 1e-9
    assert is_critical_gap(-3.5) is True
    assert is_critical_gap(1.0) is False


def test_gap_stress_loss() -> None:
    loss = gap_stress_loss(2, Decimal("2168"), Decimal("10"), 1.0)
    assert loss == pytest.approx(Decimal("433.6"))


def test_funding_helpers() -> None:
    assert funding_cost(Decimal("5"), 10, 2) == Decimal("100")
    assert funding_decision_ok(Decimal("100"), Decimal("2000"), 0.1) is True
    assert funding_decision_ok(Decimal("500"), Decimal("2000"), 0.1) is False
    assert funding_decision_ok(Decimal("0"), Decimal("0")) is True


def test_event_risk_window() -> None:
    now = datetime(2026, 12, 29, 18, 0, tzinfo=UTC)
    soon = EventRisk("CPI", now + timedelta(minutes=15))
    far = EventRisk("CPI", now + timedelta(hours=3))
    low = EventRisk("speech", now + timedelta(minutes=5), severity="low")
    assert has_critical_event([soon], now, EventWindow(30, 0)) is True
    assert has_critical_event([far], now, EventWindow(30, 0)) is False
    assert has_critical_event([low], now, EventWindow(30, 0)) is False

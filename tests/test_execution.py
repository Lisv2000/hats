from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from hats.core.models import Order, OrderStatus, OrderType, Position, Side
from hats.execution import (
    breakeven_stop,
    initial_stop,
    is_reconciled,
    reconcile_orders,
    reconcile_positions,
    risk_per_contract,
    stop_distance,
    trailing_stop,
)


def test_initial_stop_long_short() -> None:
    long_s = initial_stop(side="LONG", entry_price=Decimal("2168"), atr=Decimal("10"), atr_mult=1.5)
    assert long_s.stop_price == Decimal("2153")
    assert stop_distance(long_s) == Decimal("15")
    short_s = initial_stop(side="SHORT", entry_price=Decimal("2168"), atr=Decimal("10"), atr_mult=1.5)
    assert short_s.stop_price == Decimal("2183")
    assert risk_per_contract(long_s, Decimal("10")) == Decimal("150")


def test_trailing_stop_only_tightens_long() -> None:
    st = initial_stop(side="LONG", entry_price=Decimal("2168"), atr=Decimal("10"), atr_mult=1.5)
    st = trailing_stop(st, price=Decimal("2200"), atr=Decimal("10"), atr_mult=2.0)
    assert st.stop_price == Decimal("2180")
    st2 = trailing_stop(st, price=Decimal("2190"), atr=Decimal("10"), atr_mult=2.0)
    assert st2.stop_price == Decimal("2180")  # never widens
    st3 = trailing_stop(st2, price=Decimal("2250"), atr=Decimal("10"), atr_mult=2.0)
    assert st3.stop_price == Decimal("2230")
    assert st3.extreme_price == Decimal("2250")


def test_trailing_stop_short() -> None:
    st = initial_stop(side="SHORT", entry_price=Decimal("2168"), atr=Decimal("10"), atr_mult=1.5)
    st = trailing_stop(st, price=Decimal("2100"), atr=Decimal("10"), atr_mult=2.0)
    assert st.stop_price == Decimal("2120")
    st2 = trailing_stop(st, price=Decimal("2120"), atr=Decimal("10"), atr_mult=2.0)
    assert st2.stop_price == Decimal("2120")
    st3 = trailing_stop(st2, price=Decimal("2050"), atr=Decimal("10"), atr_mult=2.0)
    assert st3.stop_price == Decimal("2070")


def _order(oid: str) -> Order:
    t = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    return Order(order_id=oid, client_order_id=oid, symbol="IMOEXF", side=Side.BUY, order_type=OrderType.LIMIT,
                 quantity=1, status=OrderStatus.NEW, created_at=t, updated_at=t)


def _pos(symbol: str, qty: str) -> Position:
    return Position(symbol, Decimal(qty), Decimal("2168"), datetime(2026, 12, 29, 7, 0, tzinfo=UTC))


def test_reconcile_positions() -> None:
    assert reconcile_positions({"IMOEXF": Decimal("2")}, [_pos("IMOEXF", "2")]) == []
    disc = reconcile_positions({"IMOEXF": Decimal("2")}, [_pos("IMOEXF", "3")])
    assert len(disc) == 1 and disc[0].kind == "position_mismatch"
    disc2 = reconcile_positions({}, [_pos("IMOEXF", "1")])
    assert len(disc2) == 1 and disc2[0].symbol == "IMOEXF"
    # zero positions on both sides are ignored
    assert reconcile_positions({"IMOEXF": Decimal("0")}, []) == []


def test_reconcile_orders() -> None:
    assert is_reconciled(reconcile_orders({"a"}, [_order("a")]))
    disc = reconcile_orders(set(), [_order("a")])
    assert disc[0].kind == "unknown_order"
    disc2 = reconcile_orders({"a"}, [])
    assert disc2[0].kind == "missing_order"
    assert not is_reconciled(disc2)


def test_breakeven_stop_covers_both_commissions() -> None:
    be_long = breakeven_stop(side="LONG", avg_entry=Decimal("2100"))
    assert abs(be_long - Decimal("2100") * Decimal("1.0005")) < Decimal("0.01")
    be_short = breakeven_stop(side="SHORT", avg_entry=Decimal("2100"))
    assert abs(be_short - Decimal("2100") * Decimal("0.9995")) < Decimal("0.01")
    with pytest.raises(ValueError):
        breakeven_stop(side="FLAT", avg_entry=Decimal("2100"))

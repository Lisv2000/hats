from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from hats.core.models import Fill, Order, OrderStatus, OrderType, Position, Side
from hats.dashboard import collect, load_loop_state, render_html
from hats.storage.store import StateStore


def test_collect_and_render_html(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.sqlite")
    t0 = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    for i in range(5):
        store.add_equity(t0 + timedelta(minutes=5 * i), Decimal("400000") + Decimal(i * 10), "test")
    store.upsert_position(Position("IMOEXF", Decimal("10"), Decimal("2100"), t0))
    store.upsert_order(Order(order_id="o1", client_order_id="c1", symbol="IMOEXF", side=Side.BUY,
                             order_type=OrderType.MARKET, quantity=10, status=OrderStatus.FILLED,
                             created_at=t0, updated_at=t0))
    store.add_fill(Fill(fill_id="f1", order_id="o1", symbol="IMOEXF", side=Side.BUY, quantity=Decimal("10"),
                        price=Decimal("2100"), commission=Decimal("5.25"), ts=t0))
    state = {"day_start_equity": "399000", "week_start_equity": "398000", "peak_equity": "401000",
             "stop": {"side": "LONG", "entry_price": "2100", "stop_price": "2095"}, "adds_done": 1,
             "target_qty": 20}
    data = collect(store, state, now=t0 + timedelta(minutes=30), starting_equity=Decimal("400000"))
    assert data.status == "OK"
    assert len(data.equity_points) == 5
    assert data.positions and data.positions[0]["quantity"] == "10"
    html = render_html(data)
    assert "<svg" in html
    assert "IMOEXF" in html
    assert "PAPER" in html
    assert "2095" in html
    assert "400040" in html

    stale = collect(store, state, now=t0 + timedelta(hours=3), starting_equity=Decimal("400000"))
    assert stale.status == "STALE"
    assert "STALE" in render_html(stale)

    empty_store = StateStore(tmp_path / "empty.sqlite")
    empty = collect(empty_store, {}, now=t0, starting_equity=Decimal("400000"))
    assert empty.status == "STALE"
    assert "Нет данных equity" in render_html(empty)
    empty_store.close()
    store.close()


def test_load_loop_state(tmp_path: Path) -> None:
    assert load_loop_state(None) == {}
    missing = tmp_path / "missing.json"
    assert load_loop_state(missing) == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_loop_state(bad) == {}
    good = tmp_path / "good.json"
    good.write_text('{"adds_done": 1}', encoding="utf-8")
    assert load_loop_state(good) == {"adds_done": 1}

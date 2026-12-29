from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from hats.core.clock import FakeClock
from hats.core.models import Instrument
from hats.storage.store import StateStore

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "default.yaml"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 29, 10, 0, tzinfo=UTC))


@pytest.fixture
def imoexf() -> Instrument:
    return Instrument(
        symbol="IMOEXF",
        figi="FUTIMOEXF000",
        ticker="IMOEXF",
        class_code="SPBFUT",
        lot=1,
        min_price_increment=Decimal("0.5"),
        point_value=Decimal("10"),
        uid="5bcff194-f10d-4314-b9ee-56b7fdb344fd",
        initial_margin_buy=Decimal("2172.15"),
        initial_margin_sell=Decimal("2173.34"),
        is_perpetual=True,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[StateStore]:
    st = StateStore(tmp_path / "state.sqlite")
    yield st
    st.close()

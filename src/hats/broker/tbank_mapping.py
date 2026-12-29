"""Conversions between T-Invest JSON (Quotation/MoneyValue, ISO-Z times) and domain models."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from hats.core.models import Candle, Timeframe

_NANO = Decimal("1000000000")


def quotation_to_decimal(q: Mapping[str, Any] | None) -> Decimal:
    """{'units': '2193', 'nano': 500000000} -> Decimal('2193.5')."""
    if not q:
        return Decimal("0")
    units_raw = q.get("units", 0) or 0
    nano_raw = q.get("nano", 0) or 0
    return Decimal(str(units_raw)) + Decimal(str(nano_raw)) / _NANO


def decimal_to_quotation(value: Decimal) -> dict[str, Any]:
    """Decimal -> {'units': '<int>', 'nano': <int>} with truncation toward zero."""
    units = int(value)
    nano = int((value - Decimal(units)) * _NANO)
    return {"units": str(units), "nano": nano}


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp from the API (usually ending with Z) into UTC."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_candle(raw: Mapping[str, Any], symbol: str, timeframe: Timeframe) -> Candle:
    volume_buy = raw.get("volumeBuy")
    volume_sell = raw.get("volumeSell")
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        open_time=parse_utc(str(raw["time"])),
        open=quotation_to_decimal(raw.get("open")),
        high=quotation_to_decimal(raw.get("high")),
        low=quotation_to_decimal(raw.get("low")),
        close=quotation_to_decimal(raw.get("close")),
        volume=Decimal(str(raw.get("volume", "0") or "0")),
        volume_buy=Decimal(str(volume_buy)) if volume_buy is not None else None,
        volume_sell=Decimal(str(volume_sell)) if volume_sell is not None else None,
        is_complete=bool(raw.get("isComplete", True)),
    )

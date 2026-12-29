"""Candle builder: time alignment, closed-candle check, resampling 1m -> higher TF."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from hats.core.models import Candle, Timeframe

TF_SECONDS: dict[Timeframe, int] = {
    Timeframe.M1: 60,
    Timeframe.M2: 120,
    Timeframe.M3: 180,
    Timeframe.M5: 300,
    Timeframe.M10: 600,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H2: 7200,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
    Timeframe.MN1: 2592000,
}


def floor_time(dt: datetime, timeframe: Timeframe) -> datetime:
    """Floor a UTC timestamp to the start of its timeframe bucket (epoch-based)."""
    seconds = TF_SECONDS[timeframe]
    ts = dt.astimezone(UTC).timestamp()
    floored = int(ts // seconds) * seconds
    return datetime.fromtimestamp(floored, tz=UTC)


def is_closed(candle: Candle, now: datetime, timeframe: Timeframe) -> bool:
    """True when the candle's period is fully in the past and it is marked complete."""
    end = candle.open_time + timedelta(seconds=TF_SECONDS[timeframe])
    return candle.is_complete and end <= now.astimezone(UTC)


def aggregate(candles: Sequence[Candle], target: Timeframe) -> list[Candle]:
    """Aggregate lower-timeframe candles into target timeframe buckets.

    Open = first open, high = max, low = min, close = last close, volume = sum.
    A bucket is marked incomplete if any source candle is incomplete.
    """
    buckets: dict[datetime, list[Candle]] = {}
    for c in sorted(candles, key=lambda x: x.open_time):
        key = floor_time(c.open_time, target)
        buckets.setdefault(key, []).append(c)

    out: list[Candle] = []
    for key in sorted(buckets):
        group = buckets[key]
        vol_buy = sum((c.volume_buy for c in group if c.volume_buy is not None), Decimal("0")) if all(
            c.volume_buy is not None for c in group
        ) else None
        vol_sell = sum((c.volume_sell for c in group if c.volume_sell is not None), Decimal("0")) if all(
            c.volume_sell is not None for c in group
        ) else None
        out.append(
            Candle(
                symbol=group[0].symbol,
                timeframe=target,
                open_time=key,
                open=group[0].open,
                high=max(c.high for c in group),
                low=min(c.low for c in group),
                close=group[-1].close,
                volume=sum((c.volume for c in group), Decimal("0")),
                volume_buy=vol_buy,
                volume_sell=vol_sell,
                is_complete=all(c.is_complete for c in group),
            )
        )
    return out

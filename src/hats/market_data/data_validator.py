"""Data quality checks for candle series."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from hats.core.models import Candle, Timeframe
from hats.market_data.candle_builder import TF_SECONDS


@dataclass(frozen=True)
class DataQualityReport:
    n: int
    duplicates: int
    out_of_order: bool
    bad_ohlc: int
    negative_volume: int
    gaps: int
    largest_gap_minutes: float
    ok: bool


def validate_candles(candles: Sequence[Candle], timeframe: Timeframe) -> DataQualityReport:
    """Check duplicates, ordering, OHLC sanity, volume and time gaps."""
    n = len(candles)
    if n == 0:
        return DataQualityReport(0, 0, False, 0, 0, 0, 0.0, True)

    seen: set[datetime] = set()
    duplicates = 0
    out_of_order = False
    bad_ohlc = 0
    negative_volume = 0
    prev: datetime | None = None
    gaps = 0
    largest_gap = 0.0
    step = TF_SECONDS[timeframe]

    for c in candles:
        if c.open_time in seen:
            duplicates += 1
        seen.add(c.open_time)
        if prev is not None:
            if c.open_time < prev:
                out_of_order = True
            else:
                delta = (c.open_time - prev).total_seconds()
                if delta > step * 1.5:
                    gaps += 1
                    largest_gap = max(largest_gap, delta / 60.0)
        prev = c.open_time
        if c.high < max(c.open, c.close) or c.low > min(c.open, c.close):
            bad_ohlc += 1
        if c.volume < 0:
            negative_volume += 1

    ok = duplicates == 0 and not out_of_order and bad_ohlc == 0 and negative_volume == 0
    return DataQualityReport(
        n=n,
        duplicates=duplicates,
        out_of_order=out_of_order,
        bad_ohlc=bad_ohlc,
        negative_volume=negative_volume,
        gaps=gaps,
        largest_gap_minutes=round(largest_gap, 1),
        ok=ok,
    )


def is_stale(last_open_time: datetime, now: datetime, timeframe: Timeframe, *, max_age_bars: float = 2.0) -> bool:
    """True when the newest candle is older than max_age_bars * timeframe length."""
    age = now.astimezone(UTC) - last_open_time.astimezone(UTC)
    return age > timedelta(seconds=TF_SECONDS[timeframe] * max_age_bars)

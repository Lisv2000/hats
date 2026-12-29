"""Historical candle loader with Parquet cache (data/candles/<SYMBOL>_<TF>.parquet).

The loader fetches candles from the broker (read-only market data), merges them with the
local cache by open_time and returns the requested slice. Decimal values are stored as
strings to preserve exactness.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from hats.broker.base import Broker
from hats.core.models import Candle, Timeframe

_COLUMNS = [
    "symbol",
    "timeframe",
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "volume_buy",
    "volume_sell",
    "is_complete",
]


class HistoricalLoader:
    def __init__(self, broker: Broker, cache_dir: str | Path, symbol: str) -> None:
        self._broker = broker
        self._cache_dir = Path(cache_dir)
        self._symbol = symbol

    def cache_path(self, timeframe: Timeframe) -> Path:
        return self._cache_dir / f"{self._symbol}_{timeframe.value}.parquet"

    # ------------------------------------------------------------ serde
    def read_cache(self, timeframe: Timeframe) -> list[Candle]:
        path = self.cache_path(timeframe)
        if not path.exists():
            return []
        df: pd.DataFrame = pd.read_parquet(path)
        candles = [self._row_to_candle(row, timeframe) for row in df.to_dict("records")]
        return sorted(candles, key=lambda c: c.open_time)

    def write_cache(self, timeframe: Timeframe, candles: Sequence[Candle]) -> Path:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        rows = [
            {
                "symbol": c.symbol,
                "timeframe": timeframe.value,
                "open_time": c.open_time.isoformat(),
                "open": str(c.open),
                "high": str(c.high),
                "low": str(c.low),
                "close": str(c.close),
                "volume": str(c.volume),
                "volume_buy": str(c.volume_buy) if c.volume_buy is not None else None,
                "volume_sell": str(c.volume_sell) if c.volume_sell is not None else None,
                "is_complete": c.is_complete,
            }
            for c in candles
        ]
        df = pd.DataFrame(rows, columns=_COLUMNS)
        path = self.cache_path(timeframe)
        df.to_parquet(path, index=False)
        return path

    @staticmethod
    def _row_to_candle(row: Mapping[Any, Any], timeframe: Timeframe) -> Candle:
        vb = row.get("volume_buy")
        vs = row.get("volume_sell")
        return Candle(
            symbol=str(row["symbol"]),
            timeframe=timeframe,
            open_time=datetime.fromisoformat(str(row["open_time"])),
            open=Decimal(str(row["open"])),
            high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])),
            close=Decimal(str(row["close"])),
            volume=Decimal(str(row.get("volume") if row.get("volume") is not None else "0")),
            volume_buy=Decimal(str(vb)) if vb not in (None, "") and not pd.isna(vb) else None,
            volume_sell=Decimal(str(vs)) if vs not in (None, "") and not pd.isna(vs) else None,
            is_complete=bool(row.get("is_complete", True)),
        )

    # ------------------------------------------------------------- loading
    def _covers(self, cached: Sequence[Candle], start: datetime, end: datetime) -> bool:
        if not cached:
            return False
        return min(c.open_time for c in cached) <= start and max(c.open_time for c in cached) >= end

    async def load(
        self,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
        *,
        use_cache: bool = True,
        write_cache: bool = True,
    ) -> list[Candle]:
        """Return candles for [start, end], using the local cache where possible."""
        cached = self.read_cache(timeframe) if use_cache else []
        if self._covers(cached, start, end):
            return [c for c in cached if start <= c.open_time <= end]

        fresh = await self._broker.get_candles(self._symbol, timeframe, start, end)
        merged: dict[datetime, Candle] = {c.open_time: c for c in cached}
        merged.update({c.open_time: c for c in fresh})
        all_candles = [merged[k] for k in sorted(merged)]
        if write_cache:
            self.write_cache(timeframe, all_candles)
        return [c for c in all_candles if start <= c.open_time <= end]

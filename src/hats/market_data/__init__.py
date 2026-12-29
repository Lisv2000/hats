"""Market data: historical loader, candle builder, validation, capability registry."""

from hats.market_data.candle_builder import aggregate, floor_time, is_closed
from hats.market_data.capability_registry import (
    Capability,
    CapabilityState,
    DataCapabilityRegistry,
    DataUnavailableError,
)
from hats.market_data.data_validator import DataQualityReport, is_stale, validate_candles
from hats.market_data.historical_loader import HistoricalLoader

__all__ = [
    "Capability",
    "CapabilityState",
    "DataCapabilityRegistry",
    "DataQualityReport",
    "DataUnavailableError",
    "HistoricalLoader",
    "aggregate",
    "floor_time",
    "is_closed",
    "is_stale",
    "validate_candles",
]

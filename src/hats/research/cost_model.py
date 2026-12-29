"""Full round-trip cost model for research: commission both sides + slippage (spread if data exists)."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class ResearchCostModel:
    commission_rate: float = 0.00025  # per side
    slippage_ticks: int = 1
    tick_size: float = 0.5
    spread_ticks: float | None = None  # no spread data in the feed -> None (reported as N/A)

    def round_trip_pct(self, price: float) -> float:
        """Round-trip cost in % of price (commission 2 sides + slippage 2 sides + spread if set)."""
        comm = 2.0 * self.commission_rate * 100.0
        slip = 2.0 * self.slippage_ticks * self.tick_size / price * 100.0
        spread = 0.0 if self.spread_ticks is None else self.spread_ticks * self.tick_size / price * 100.0
        return comm + slip + spread

    def round_trip_pct_series(self, prices: pd.Series) -> pd.Series:
        return prices.astype(float).map(self.round_trip_pct)

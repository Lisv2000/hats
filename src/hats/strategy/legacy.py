"""LegacyScoreStrategy — frozen legacy score strategy (kept for reference, not promoted to LIVE).

Wraps the existing scoring pipeline: component_signals -> score_series (thresholds 65 / 75).
New research hypotheses must NOT modify this class; they live in `hats.research`.
"""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd

from hats.strategy.scoring import (
    CONFIRMATION_THRESHOLD,
    ENTRY_THRESHOLD,
    MANDATORY,
    WEIGHTS_M5,
    WEIGHTS_M15,
    component_signals,
    score_series,
)


class LegacyScoreStrategy:
    name = "LegacyScoreStrategy"

    def __init__(self, weights: dict[str, float] | None = None, entry_score: float = ENTRY_THRESHOLD,
                 confirmation_score: float = CONFIRMATION_THRESHOLD,
                 mandatory: Sequence[str] = MANDATORY) -> None:
        self.weights = dict(weights or WEIGHTS_M5)
        self.entry_score = entry_score
        self.confirmation_score = confirmation_score
        self.mandatory = tuple(mandatory)

    def scores(self, df: pd.DataFrame, side: str) -> pd.Series:
        return score_series(component_signals(df), self.weights, side, mandatory=self.mandatory)

    def entries(self, df: pd.DataFrame) -> dict[str, pd.Series]:
        long_s = self.scores(df, "LONG")
        short_s = self.scores(df, "SHORT")
        return {"LONG": (long_s >= self.entry_score).fillna(False),
                "SHORT": (short_s >= self.entry_score).fillna(False)}

    @staticmethod
    def confirmation_weights() -> dict[str, float]:
        return dict(WEIGHTS_M15)

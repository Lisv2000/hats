"""Research layer: features, events, forward returns, excursions, barriers, statistics, validation."""

from hats.research.barrier_analysis import first_passage
from hats.research.cost_model import ResearchCostModel
from hats.research.events import EVENTS, build_events
from hats.research.excursion import excursion_summary, excursion_windows
from hats.research.features import build_features, volume_field_quality
from hats.research.forward_returns import HORIZONS, forward_returns
from hats.research.hypothesis_registry import HYPOTHESES, Hypothesis, registry_json
from hats.research.reports import markdown_table, verdict
from hats.research.statistical_tests import (
    benjamini_hochberg,
    block_bootstrap_ci,
    mean_ci,
    t_stat_pvalue,
)

__all__ = [
    "EVENTS",
    "HORIZONS",
    "HYPOTHESES",
    "Hypothesis",
    "ResearchCostModel",
    "benjamini_hochberg",
    "block_bootstrap_ci",
    "build_events",
    "build_features",
    "excursion_summary",
    "excursion_windows",
    "first_passage",
    "forward_returns",
    "markdown_table",
    "mean_ci",
    "registry_json",
    "t_stat_pvalue",
    "verdict",
    "volume_field_quality",
]

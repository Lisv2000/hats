"""Entry scaling (50/50) and M15 confirmation rules from STRATEGY_SPEC.md."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScalePlan:
    target: int
    first: int
    second: int

    @property
    def skipped(self) -> bool:
        return self.target < 2 or self.first <= 0


@dataclass(frozen=True)
class AddDecision:
    allowed: bool
    reason: str


def plan_scaled_entry(target: int, first_pct: int = 50, second_pct: int = 50) -> ScalePlan:
    """Split a target quantity into the first (M5) and second (M15 confirmation) parts.

    target < 2 -> skipped; odd target: remainder goes to the second part.
    """
    if target < 2:
        return ScalePlan(target=target, first=0, second=0)
    if first_pct + second_pct != 100:
        raise ValueError("first_pct + second_pct must equal 100")
    first = (target * first_pct) // 100
    if first < 1:
        first = 1
    second = target - first
    return ScalePlan(target=target, first=first, second=second)


def evaluate_add(
    *,
    entry_side: str,
    first_side: str,
    score_m15: float | None,
    pnl_after_costs: float,
    minutes_since_entry: float,
    distance_atr: float,
    adds_done: int,
    confirmation_score: float = 75.0,
    timeout_min: int = 30,
    max_add_distance_atr: float = 1.5,
    max_initial_adds: int = 1,
    profit_pct: float | None = None,
    min_profit_pct: float = 0.25,
) -> AddDecision:
    """Decide whether the M15 confirmation allows the second 50% add.

    If `profit_pct` (price move in favour from the entry, %) is supplied, the add
    additionally requires a move strictly greater than `min_profit_pct`.
    """
    if adds_done >= max_initial_adds:
        return AddDecision(False, "max_initial_adds reached")
    if entry_side != first_side:
        return AddDecision(False, "opposite side")
    if score_m15 is None:
        return AddDecision(False, "no M15 score")
    if score_m15 < confirmation_score:
        return AddDecision(False, f"M15 score {score_m15:.1f} < {confirmation_score:g}")
    if minutes_since_entry > timeout_min:
        return AddDecision(False, "confirmation timeout")
    if pnl_after_costs <= 0:
        return AddDecision(False, "position is not profitable after costs")
    if profit_pct is not None and profit_pct <= min_profit_pct:
        return AddDecision(False, f"profit {profit_pct:.3f}% <= {min_profit_pct:g}%")
    if distance_atr > max_add_distance_atr:
        return AddDecision(False, "add distance exceeds ATR limit")
    return AddDecision(True, "ok")


def evaluate_profit_add(
    *,
    profit_pct: float,
    adds_done: int,
    max_initial_adds: int = 1,
    min_profit_pct: float = 0.25,
) -> AddDecision:
    """Price-based add rule (no M15 feed needed): add only when the price move in favour
    from the average entry is strictly above `min_profit_pct` percent."""
    if adds_done >= max_initial_adds:
        return AddDecision(False, "max_initial_adds reached")
    if profit_pct <= min_profit_pct:
        return AddDecision(False, f"profit {profit_pct:.3f}% <= {min_profit_pct:g}%")
    return AddDecision(True, "ok")


def opposite_confirmation(entry_side: str, confirmed_side: str, score_m15: float | None,
                          confirmation_score: float = 75.0) -> bool:
    """M15 opposite signal with score above threshold requires closing the position."""
    if score_m15 is None:
        return False
    return confirmed_side != entry_side and score_m15 >= confirmation_score

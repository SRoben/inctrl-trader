from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings


@dataclass(frozen=True)
class RankedOpportunity:
    market: str
    narrative_id: str
    conviction_score: Decimal
    expected_growth_score: Decimal
    blocked: bool
    explanation: str
    components: dict[str, str]


@dataclass(frozen=True)
class TradeFrequencyDecision:
    action: str
    top_opportunity: RankedOpportunity | None
    actionable_count: int
    explanation: str
    idle_allowed: bool


class TradeFrequencyController:
    """Prevent overtrading — every trade must exceed conviction threshold or remain idle."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def evaluate(self, opportunities: list[RankedOpportunity]) -> TradeFrequencyDecision:
        threshold = Decimal(str(self._settings.alpha_min_conviction_score))
        actionable = [
            opp
            for opp in opportunities
            if not opp.blocked and opp.conviction_score >= threshold
        ]

        if not actionable:
            return TradeFrequencyDecision(
                action="idle",
                top_opportunity=None,
                actionable_count=0,
                explanation=(
                    "No opportunity exceeds minimum conviction threshold; "
                    "remaining in cash is optimal for survival and growth."
                ),
                idle_allowed=True,
            )

        top = max(actionable, key=lambda o: o.expected_growth_score)
        return TradeFrequencyDecision(
            action="consider_entry",
            top_opportunity=top,
            actionable_count=len(actionable),
            explanation=(
                f"Top opportunity {top.market} (conviction {top.conviction_score:.1f}, "
                f"expected growth {top.expected_growth_score:.1f}) justifies a single "
                f"high-conviction entry. {len(actionable)} candidate(s) exceed threshold "
                f"{threshold:.0f}; prefer one strong trade over many mediocre ones."
            ),
            idle_allowed=True,
        )

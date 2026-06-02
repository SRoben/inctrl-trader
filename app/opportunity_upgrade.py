from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.trade_frequency_controller import RankedOpportunity


@dataclass(frozen=True)
class UpgradeRecommendation:
    from_market: str | None
    to_market: str
    growth_delta: Decimal
    recommended: bool
    explanation: str


class OpportunityUpgradeEngine:
    """Recommend upgrades only when expected growth improvement is material."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def evaluate(
        self,
        ranked: list[RankedOpportunity],
        current_market: str | None,
    ) -> UpgradeRecommendation | None:
        if not ranked:
            return None

        top = ranked[0]
        min_delta = Decimal(str(self._settings.alpha_upgrade_min_growth_delta))

        if current_market is None:
            return UpgradeRecommendation(
                from_market=None,
                to_market=top.market,
                growth_delta=top.expected_growth_score,
                recommended=not top.blocked,
                explanation=(
                    f"No current position; top growth candidate is {top.market} "
                    f"(expected growth {top.expected_growth_score:.1f})."
                ),
            )

        current = next((o for o in ranked if o.market == current_market), None)
        if current is None:
            return UpgradeRecommendation(
                from_market=current_market,
                to_market=top.market,
                growth_delta=top.expected_growth_score,
                recommended=not top.blocked,
                explanation=(
                    f"Current holding {current_market} not in ranked set; "
                    f"consider {top.market} for higher growth potential."
                ),
            )

        delta = top.expected_growth_score - current.expected_growth_score
        recommended = delta >= min_delta * Decimal("100") and not top.blocked
        if recommended:
            explanation = (
                f"Upgrade from {current_market} to {top.market}: "
                f"growth delta {delta:.1f} exceeds minimum {min_delta * 100:.0f}."
            )
        else:
            explanation = (
                f"Hold {current_market}; upgrade to {top.market} not justified "
                f"(delta {delta:.1f} below threshold)."
            )

        return UpgradeRecommendation(
            from_market=current_market,
            to_market=top.market,
            growth_delta=delta,
            recommended=recommended,
            explanation=explanation,
        )

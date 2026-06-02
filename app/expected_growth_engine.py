from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.trade_frequency_controller import RankedOpportunity


@dataclass(frozen=True)
class GrowthEstimate:
    score: Decimal
    annual_return_low: Decimal
    annual_return_high: Decimal
    annual_return_mid: Decimal
    explanation: str


@dataclass(frozen=True)
class PortfolioGrowthEstimate:
    weighted_score: Decimal
    annual_return_low: Decimal
    annual_return_high: Decimal
    annual_return_mid: Decimal
    explanation: str


class ExpectedGrowthEngine:
    """Map expected growth scores to return estimates for allocation and FI planning."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._return_min = Decimal(str(settings.fi_expected_return_min))
        self._return_max = Decimal(str(settings.fi_expected_return_max))

    def score_to_estimate(self, score: Decimal, *, market: str = "portfolio") -> GrowthEstimate:
        normalized = max(Decimal("0"), min(Decimal("100"), score)) / Decimal("100")
        low = self._return_min * normalized
        high = self._return_max * normalized
        mid = (low + high) / Decimal("2")
        explanation = (
            f"{market} growth score {score:.1f}/100 maps to "
            f"{low:.1%}–{high:.1%} expected annual return."
        )
        return GrowthEstimate(
            score=score,
            annual_return_low=low,
            annual_return_high=high,
            annual_return_mid=mid,
            explanation=explanation,
        )

    def portfolio_estimate(
        self,
        opportunities: list[RankedOpportunity],
        weights: dict[str, Decimal],
    ) -> PortfolioGrowthEstimate:
        if not weights:
            return PortfolioGrowthEstimate(
                weighted_score=Decimal("0"),
                annual_return_low=Decimal("0"),
                annual_return_high=Decimal("0"),
                annual_return_mid=Decimal("0"),
                explanation="No deployed capital; portfolio expected growth is zero.",
            )

        weighted_score = Decimal("0")
        for opp in opportunities:
            weight = weights.get(opp.market, Decimal("0"))
            weighted_score += opp.expected_growth_score * weight

        estimate = self.score_to_estimate(weighted_score, market="portfolio")
        return PortfolioGrowthEstimate(
            weighted_score=weighted_score,
            annual_return_low=estimate.annual_return_low,
            annual_return_high=estimate.annual_return_high,
            annual_return_mid=estimate.annual_return_mid,
            explanation=(
                f"Portfolio weighted growth score {weighted_score:.1f}; "
                f"expected return {estimate.annual_return_low:.1%}–"
                f"{estimate.annual_return_high:.1%}."
            ),
        )

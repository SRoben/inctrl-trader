from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.expected_growth_engine import ExpectedGrowthEngine
from app.trade_frequency_controller import RankedOpportunity


@dataclass(frozen=True)
class OptimizedWeight:
    market: str
    weight: Decimal
    expected_growth_score: Decimal


@dataclass(frozen=True)
class GrowthOptimizationResult:
    weights: tuple[OptimizedWeight, ...]
    portfolio_growth_score: Decimal
    expected_annual_return_mid: Decimal
    explanation: str


class PortfolioGrowthOptimizer:
    """Maximize expected portfolio growth via growth-score-weighted allocation."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._growth_engine = ExpectedGrowthEngine(settings)

    def optimize(
        self,
        opportunities: list[RankedOpportunity],
    ) -> GrowthOptimizationResult:
        min_growth = Decimal(str(self._settings.allocation_min_growth_score))
        min_conviction = Decimal(str(self._settings.alpha_min_conviction_score))
        boost = Decimal(str(self._settings.allocation_top_opportunity_boost))

        eligible = [
            opp
            for opp in opportunities
            if not opp.blocked
            and opp.expected_growth_score >= min_growth
            and opp.conviction_score >= min_conviction
        ]
        if not eligible:
            return GrowthOptimizationResult(
                weights=(),
                portfolio_growth_score=Decimal("0"),
                expected_annual_return_mid=Decimal("0"),
                explanation="No eligible opportunities for growth optimization.",
            )

        eligible.sort(key=lambda o: o.expected_growth_score, reverse=True)
        top = eligible[0].market
        raw: dict[str, Decimal] = {}
        for opp in eligible:
            w = opp.expected_growth_score ** 2
            if opp.market == top:
                w *= boost
            raw[opp.market] = w

        total = sum(raw.values())
        weights = tuple(
            OptimizedWeight(
                market=market,
                weight=raw[market] / total,
                expected_growth_score=next(
                    o.expected_growth_score for o in eligible if o.market == market
                ),
            )
            for market in raw
        )
        weight_map = {item.market: item.weight for item in weights}
        portfolio_est = self._growth_engine.portfolio_estimate(eligible, weight_map)
        explanation = (
            f"Optimized {len(weights)} position(s) for max expected growth; "
            f"portfolio score {portfolio_est.weighted_score:.1f}."
        )
        return GrowthOptimizationResult(
            weights=weights,
            portfolio_growth_score=portfolio_est.weighted_score,
            expected_annual_return_mid=portfolio_est.annual_return_mid,
            explanation=explanation,
        )

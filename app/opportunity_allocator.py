from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.position_sizing import PositionSizingEngine
from app.trade_frequency_controller import RankedOpportunity


@dataclass(frozen=True)
class MarketAllocation:
    market: str
    allocation_eur: Decimal
    allocation_pct: Decimal
    expected_growth_score: Decimal
    explanation: str


@dataclass(frozen=True)
class OpportunityAllocationResult:
    allocations: tuple[MarketAllocation, ...]
    deployable_eur: Decimal
    cash_remaining_eur: Decimal
    explanation: str


class OpportunityAllocator:
    """Allocate capital to best opportunities only — weighted by expected growth."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._sizing = PositionSizingEngine(settings)

    def allocate(
        self,
        opportunities: list[RankedOpportunity],
        *,
        total_capital: Decimal,
        deployable_eur: Decimal,
        risk_scale: Decimal = Decimal("1"),
    ) -> OpportunityAllocationResult:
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
            return OpportunityAllocationResult(
                allocations=(),
                deployable_eur=Decimal("0"),
                cash_remaining_eur=total_capital,
                explanation="No eligible opportunities; weak candidates receive zero allocation.",
            )

        eligible.sort(key=lambda o: o.expected_growth_score, reverse=True)
        top_market = eligible[0].market

        weights_raw: dict[str, Decimal] = {}
        for opp in eligible:
            weight = opp.expected_growth_score ** 2
            if opp.market == top_market:
                weight *= boost
            weights_raw[opp.market] = weight

        total_weight = sum(weights_raw.values())
        allocations: list[MarketAllocation] = []
        allocated_sum = Decimal("0")

        for opp in eligible:
            weight = weights_raw[opp.market] / total_weight
            sized = self._sizing.compute(
                opp.market,
                total_capital=total_capital,
                growth_score=opp.expected_growth_score,
                weight=weight,
                deployable_eur=deployable_eur,
                risk_scale=risk_scale,
            )
            if sized.allocation_eur <= 0:
                continue
            allocations.append(
                MarketAllocation(
                    market=opp.market,
                    allocation_eur=sized.allocation_eur,
                    allocation_pct=sized.allocation_pct,
                    expected_growth_score=opp.expected_growth_score,
                    explanation=sized.explanation,
                )
            )
            allocated_sum += sized.allocation_eur

        cash_remaining = max(Decimal("0"), total_capital - allocated_sum)
        explanation = (
            f"Allocated €{allocated_sum:.2f} across {len(allocations)} opportunity(ies) "
            f"by expected growth; top {top_market} receives largest share."
        )
        return OpportunityAllocationResult(
            allocations=tuple(allocations),
            deployable_eur=allocated_sum,
            cash_remaining_eur=cash_remaining,
            explanation=explanation,
        )

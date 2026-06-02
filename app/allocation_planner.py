from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.idle_allocator import IdleAllocator
from app.opportunity_allocator import OpportunityAllocator
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyDecision


@dataclass(frozen=True)
class AllocationPlan:
    mode: str
    opportunity_allocations: tuple
    idle_allocations: tuple
    total_capital: Decimal
    deployable_eur: Decimal
    cash_eur: Decimal
    explanation: str


class AllocationPlanner:
    """Plan capital allocation: opportunities when strong, idle when weak."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._opportunity = OpportunityAllocator(settings)
        self._idle = IdleAllocator(settings)

    def plan(
        self,
        opportunities: list[RankedOpportunity],
        *,
        total_capital: Decimal,
        frequency: TradeFrequencyDecision,
        risk_scale: Decimal = Decimal("1"),
    ) -> AllocationPlan:
        max_deploy = Decimal(str(self._settings.allocation_max_deploy_pct))
        deployable = total_capital * max_deploy * risk_scale

        if frequency.action == "idle" or not opportunities:
            idle = self._idle.allocate(
                total_capital=total_capital,
                reason="insufficient_conviction",
            )
            return AllocationPlan(
                mode="idle",
                opportunity_allocations=(),
                idle_allocations=idle.allocations,
                total_capital=total_capital,
                deployable_eur=Decimal("0"),
                cash_eur=idle.cash_eur,
                explanation=idle.explanation,
            )

        opp_result = self._opportunity.allocate(
            opportunities,
            total_capital=total_capital,
            deployable_eur=deployable,
            risk_scale=risk_scale,
        )
        return AllocationPlan(
            mode="opportunity",
            opportunity_allocations=opp_result.allocations,
            idle_allocations=(),
            total_capital=total_capital,
            deployable_eur=opp_result.deployable_eur,
            cash_eur=opp_result.cash_remaining_eur,
            explanation=opp_result.explanation,
        )

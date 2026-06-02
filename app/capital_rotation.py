from dataclasses import dataclass
from decimal import Decimal

from app.opportunity_allocator import MarketAllocation


@dataclass(frozen=True)
class RotationAction:
    action: str
    market: str
    amount_eur: Decimal
    reason: str


@dataclass(frozen=True)
class CapitalRotationResult:
    actions: tuple[RotationAction, ...]
    explanation: str


class CapitalRotationEngine:
    """Recommend capital rotation from lower-growth holdings to higher-growth targets."""

    def recommend(
        self,
        *,
        current_holdings: dict[str, Decimal],
        target_allocations: tuple[MarketAllocation, ...],
        growth_scores: dict[str, Decimal],
    ) -> CapitalRotationResult:
        actions: list[RotationAction] = []
        target_map = {item.market: item.allocation_eur for item in target_allocations}

        for market, held in current_holdings.items():
            target = target_map.get(market, Decimal("0"))
            if held > target + Decimal("1"):
                actions.append(
                    RotationAction(
                        action="reduce",
                        market=market,
                        amount_eur=held - target,
                        reason="Rotate capital from lower-priority holding.",
                    )
                )

        for item in target_allocations:
            held = current_holdings.get(item.market, Decimal("0"))
            if item.allocation_eur > held + Decimal("1"):
                actions.append(
                    RotationAction(
                        action="increase",
                        market=item.market,
                        amount_eur=item.allocation_eur - held,
                        reason=(
                            f"Increase {item.market} (growth score "
                            f"{item.expected_growth_score:.0f})."
                        ),
                    )
                )

        for market in current_holdings:
            if market not in target_map and current_holdings[market] > Decimal("0"):
                score = growth_scores.get(market, Decimal("0"))
                actions.append(
                    RotationAction(
                        action="exit",
                        market=market,
                        amount_eur=current_holdings[market],
                        reason=f"Exit weak holding (growth score {score:.0f}).",
                    )
                )

        if not actions:
            explanation = "Portfolio aligned with target allocation; no rotation needed."
        else:
            explanation = f"{len(actions)} rotation action(s) recommended to maximize growth."

        return CapitalRotationResult(actions=tuple(actions), explanation=explanation)

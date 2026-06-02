from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings


@dataclass(frozen=True)
class IdleAllocation:
    asset_class: str
    market: str | None
    allocation_eur: Decimal
    allocation_pct: Decimal
    explanation: str


@dataclass(frozen=True)
class IdleAllocationResult:
    allocations: tuple[IdleAllocation, ...]
    cash_eur: Decimal
    cash_pct: Decimal
    mode: str
    explanation: str


class IdleAllocator:
    """Hold cash, stable core positions, or defensive allocation when opportunities are weak."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def allocate(
        self,
        *,
        total_capital: Decimal,
        reason: str = "weak_opportunities",
    ) -> IdleAllocationResult:
        cash_pct = Decimal(str(self._settings.idle_cash_min_pct))
        defensive_pct = Decimal(str(self._settings.idle_defensive_allocation_pct))
        defensive_markets = self._settings.idle_defensive_markets_list

        cash_eur = total_capital * cash_pct
        defensive_total = total_capital * defensive_pct
        per_defensive = (
            defensive_total / Decimal(len(defensive_markets))
            if defensive_markets
            else Decimal("0")
        )

        allocations: list[IdleAllocation] = []
        for market in defensive_markets:
            pct = per_defensive / total_capital if total_capital > 0 else Decimal("0")
            allocations.append(
                IdleAllocation(
                    asset_class="defensive",
                    market=market,
                    allocation_eur=per_defensive,
                    allocation_pct=pct,
                    explanation=(
                        f"Defensive core allocation to {market} while opportunities are weak."
                    ),
                )
            )

        remaining = max(Decimal("0"), total_capital - cash_eur - defensive_total)
        if remaining > 0:
            extra_cash_pct = remaining / total_capital if total_capital > 0 else Decimal("0")
            cash_eur += remaining
            cash_pct += extra_cash_pct

        allocations.insert(
            0,
            IdleAllocation(
                asset_class="cash",
                market=None,
                allocation_eur=cash_eur,
                allocation_pct=cash_pct,
                explanation="Cash is a valid position when conviction is insufficient.",
            ),
        )

        explanation = (
            f"Idle mode ({reason}): {cash_pct:.0%} cash, "
            f"{defensive_pct:.0%} defensive across {len(defensive_markets)} core market(s)."
        )
        return IdleAllocationResult(
            allocations=tuple(allocations),
            cash_eur=cash_eur,
            cash_pct=cash_pct,
            mode="idle",
            explanation=explanation,
        )

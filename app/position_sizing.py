from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings


@dataclass(frozen=True)
class PositionSize:
    market: str
    allocation_eur: Decimal
    allocation_pct: Decimal
    capped: bool
    explanation: str


class PositionSizingEngine:
    """Size positions by expected growth and risk constraints."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def compute(
        self,
        market: str,
        *,
        total_capital: Decimal,
        growth_score: Decimal,
        weight: Decimal,
        deployable_eur: Decimal,
        risk_scale: Decimal = Decimal("1"),
    ) -> PositionSize:
        if weight <= 0 or deployable_eur <= 0:
            return PositionSize(
                market=market,
                allocation_eur=Decimal("0"),
                allocation_pct=Decimal("0"),
                capped=False,
                explanation=f"{market}: zero weight — no allocation.",
            )

        raw = deployable_eur * weight
        score_factor = growth_score / Decimal("100")
        sized = raw * score_factor * risk_scale

        max_single = total_capital * Decimal(str(self._settings.position_sizing_max_single_pct))
        max_position = Decimal(str(self._settings.max_position_size_eur))
        cap = min(max_single, max_position)
        capped = sized > cap
        final = min(sized, cap)

        pct = final / total_capital if total_capital > 0 else Decimal("0")
        explanation = (
            f"{market}: €{final:.2f} ({pct:.1%} of capital), "
            f"growth score {growth_score:.0f}, weight {weight:.2f}"
            f"{', capped' if capped else ''}."
        )
        return PositionSize(
            market=market,
            allocation_eur=final,
            allocation_pct=pct,
            capped=capped,
            explanation=explanation,
        )

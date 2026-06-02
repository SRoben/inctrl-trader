from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings


@dataclass(frozen=True)
class NarrativeBudgetResult:
    narrative_id: str
    current_exposure_pct: Decimal
    budget_remaining_pct: Decimal
    at_limit: bool
    explanation: str


class NarrativeRiskBudgetService:
    """Cap exposure per narrative to protect survival probability."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def evaluate(
        self,
        narrative_id: str,
        narrative_exposure: dict[str, Decimal],
        portfolio_value: Decimal,
    ) -> NarrativeBudgetResult:
        max_pct = Decimal(str(self._settings.alpha_narrative_risk_budget_pct))
        current = narrative_exposure.get(narrative_id, Decimal("0"))
        if portfolio_value > 0:
            current_pct = current / portfolio_value
        else:
            current_pct = Decimal("0")

        remaining = max(Decimal("0"), max_pct - current_pct)
        at_limit = current_pct >= max_pct

        if at_limit:
            explanation = (
                f"Narrative '{narrative_id}' at risk budget limit "
                f"({current_pct:.1%} of {max_pct:.0%} max); no new exposure."
            )
        else:
            explanation = (
                f"Narrative '{narrative_id}' has {remaining:.1%} budget remaining "
                f"({current_pct:.1%} used of {max_pct:.0%} max)."
            )

        return NarrativeBudgetResult(
            narrative_id=narrative_id,
            current_exposure_pct=current_pct,
            budget_remaining_pct=remaining,
            at_limit=at_limit,
            explanation=explanation,
        )

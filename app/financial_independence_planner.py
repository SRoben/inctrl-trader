import math
from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.expected_growth_engine import ExpectedGrowthEngine, PortfolioGrowthEstimate


@dataclass(frozen=True)
class FITimeline:
    years_at_return_low: Decimal | None
    years_at_return_mid: Decimal | None
    years_at_return_high: Decimal | None


@dataclass(frozen=True)
class FinancialIndependenceStatus:
    current_capital_eur: Decimal
    target_annual_net_income_eur: Decimal
    required_capital_eur: Decimal
    progress_pct: Decimal
    expected_return_low: Decimal
    expected_return_mid: Decimal
    expected_return_high: Decimal
    portfolio_growth_score: Decimal
    growth_score_source: str
    timeline: FITimeline
    explanation: str


class FinancialIndependencePlanner:
    """Growth-based FI planning using ranked opportunity expected returns."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._growth_engine = ExpectedGrowthEngine(settings)

    def evaluate(
        self,
        *,
        current_capital: Decimal,
        portfolio_growth_score: Decimal | None = None,
        growth_estimate: PortfolioGrowthEstimate | None = None,
        actionable_opportunity_count: int = 0,
    ) -> FinancialIndependenceStatus:
        target_income = Decimal(str(self._settings.fi_target_annual_net_income_eur))
        withdrawal_rate = Decimal(str(self._settings.fi_safe_withdrawal_rate))
        required = target_income / withdrawal_rate if withdrawal_rate > 0 else Decimal("0")

        progress = (
            (current_capital / required) * Decimal("100")
            if required > 0
            else Decimal("0")
        )
        progress = min(Decimal("100"), progress)

        if growth_estimate is not None:
            score = growth_estimate.weighted_score
            estimate = self._growth_engine.score_to_estimate(score, market="portfolio")
            estimate = type(estimate)(
                score=score,
                annual_return_low=growth_estimate.annual_return_low,
                annual_return_high=growth_estimate.annual_return_high,
                annual_return_mid=growth_estimate.annual_return_mid,
                explanation=growth_estimate.explanation,
            )
            source = "ranked_opportunities"
        elif portfolio_growth_score is not None and portfolio_growth_score > 0:
            score = portfolio_growth_score
            estimate = self._growth_engine.score_to_estimate(score, market="portfolio")
            source = "portfolio_growth_score"
        else:
            score = Decimal("0")
            estimate = self._growth_engine.score_to_estimate(Decimal("0"), market="portfolio")
            source = "idle_cash"

        cash_drag = Decimal(str(self._settings.fi_cash_drag_factor))
        if actionable_opportunity_count == 0 and cash_drag > 0:
            estimate = type(estimate)(
                score=score,
                annual_return_low=max(Decimal("0"), estimate.annual_return_low - cash_drag),
                annual_return_high=max(Decimal("0"), estimate.annual_return_high - cash_drag),
                annual_return_mid=max(Decimal("0"), estimate.annual_return_mid - cash_drag),
                explanation=(
                    f"{estimate.explanation} Cash drag {cash_drag:.1%} applied — "
                    "no actionable opportunities."
                ),
            )

        timeline = FITimeline(
            years_at_return_low=self._years_to_target(
                current_capital, required, estimate.annual_return_low
            ),
            years_at_return_mid=self._years_to_target(
                current_capital, required, estimate.annual_return_mid
            ),
            years_at_return_high=self._years_to_target(
                current_capital, required, estimate.annual_return_high
            ),
        )

        explanation = (
            f"FI progress {progress:.1f}% (€{current_capital:.2f} of €{required:.2f} required "
            f"for €{target_income:.0f}/yr at {withdrawal_rate:.0%} withdrawal). "
            f"Growth score {score:.1f} from {source}; "
            f"expected return {estimate.annual_return_low:.1%}–"
            f"{estimate.annual_return_high:.1%} (mid {estimate.annual_return_mid:.1%}). "
            f"{actionable_opportunity_count} actionable ranked opportunity(ies)."
        )
        if timeline.years_at_return_mid is not None:
            explanation += f" Mid-return FI timeline ~{timeline.years_at_return_mid} years."
        elif actionable_opportunity_count == 0:
            explanation += " No actionable opportunities — timeline assumes cash/idle growth."

        return FinancialIndependenceStatus(
            current_capital_eur=current_capital,
            target_annual_net_income_eur=target_income,
            required_capital_eur=required,
            progress_pct=progress,
            expected_return_low=estimate.annual_return_low,
            expected_return_mid=estimate.annual_return_mid,
            expected_return_high=estimate.annual_return_high,
            portfolio_growth_score=score,
            growth_score_source=source,
            timeline=timeline,
            explanation=explanation,
        )

    @staticmethod
    def _years_to_target(
        current: Decimal,
        required: Decimal,
        annual_return: Decimal,
    ) -> Decimal | None:
        if current >= required:
            return Decimal("0")
        if annual_return <= 0:
            return None
        ratio = float(required / current)
        years = math.log(ratio) / math.log(float(1 + annual_return))
        return Decimal(str(round(years, 1)))

"""Canonical portfolio objective for Inctrl Trader.

All ranking, allocation, and paper decision paths optimize for this objective.
"""

from dataclasses import dataclass

PRIMARY_OBJECTIVE = "maximize_expected_portfolio_value_growth"

OPTIMIZE_FOR = (
    "expected_growth",
    "risk_adjusted_return",
    "survival",
    "capital_efficiency",
)

DO_NOT_OPTIMIZE_FOR = (
    "win_rate",
    "trade_count",
    "daily_activity",
)

VALID_OUTCOMES = (
    "cash_allocation",
    "zero_trades",
    "single_high_conviction_trade",
    "selective_rotation",
)


@dataclass(frozen=True)
class PortfolioObjective:
    primary: str
    optimize_for: tuple[str, ...]
    do_not_optimize_for: tuple[str, ...]
    valid_outcomes: tuple[str, ...]
    principles: tuple[str, ...]
    explanation: str


OBJECTIVE = PortfolioObjective(
    primary=PRIMARY_OBJECTIVE,
    optimize_for=OPTIMIZE_FOR,
    do_not_optimize_for=DO_NOT_OPTIMIZE_FOR,
    valid_outcomes=VALID_OUTCOMES,
    principles=(
        "Cash is a valid allocation.",
        "Zero trades is a valid outcome.",
        "One high-conviction trade beats ten mediocre trades.",
        "Idle when conviction is insufficient — do not force activity.",
    ),
    explanation=(
        "Maximize expected portfolio value growth via conviction-weighted, "
        "risk-adjusted opportunities. Survival and capital efficiency take "
        "precedence over activity metrics."
    ),
)


def objective_to_dict() -> dict:
    return {
        "primary": OBJECTIVE.primary,
        "optimize_for": list(OBJECTIVE.optimize_for),
        "do_not_optimize_for": list(OBJECTIVE.do_not_optimize_for),
        "valid_outcomes": list(OBJECTIVE.valid_outcomes),
        "principles": list(OBJECTIVE.principles),
        "explanation": OBJECTIVE.explanation,
    }

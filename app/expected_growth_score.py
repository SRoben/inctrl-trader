from dataclasses import dataclass
from decimal import Decimal

from app.asset_tiering import AssetTieringService
from app.config import Settings


@dataclass(frozen=True)
class ExpectedGrowthScore:
    score: Decimal
    conviction_component: Decimal
    relative_strength_component: Decimal
    evidence_component: Decimal
    survival_multiplier: Decimal
    explanation: str


def compute_expected_growth_score(
    settings: Settings,
    tiering: AssetTieringService,
    *,
    market: str,
    tier,
    conviction: Decimal,
    relative_strength: Decimal,
    historical_evidence: Decimal,
) -> ExpectedGrowthScore:
    """Estimate contribution to long-term portfolio growth — not trade frequency."""
    conviction_component = conviction * Decimal(str(settings.alpha_growth_conviction_weight))
    rs_component = relative_strength * Decimal(str(settings.alpha_growth_relative_strength_weight))
    evidence_component = historical_evidence * Decimal(
        str(settings.alpha_growth_evidence_weight)
    )
    survival = tiering.survival_multiplier(tier)
    raw = (conviction_component + rs_component + evidence_component) / Decimal("100")
    score = max(Decimal("0"), min(Decimal("100"), raw * survival * Decimal("100")))
    explanation = (
        f"{market} expected growth {score:.1f}/100 "
        f"(conviction={conviction:.0f}, RS={relative_strength:.0f}, "
        f"evidence={historical_evidence:.0f}, survival×{survival:.2f}). "
        "Optimizes portfolio growth, not trade count."
    )
    return ExpectedGrowthScore(
        score=score,
        conviction_component=conviction_component,
        relative_strength_component=rs_component,
        evidence_component=evidence_component,
        survival_multiplier=survival,
        explanation=explanation,
    )

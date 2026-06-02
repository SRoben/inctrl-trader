from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import MarketSnapshot


@dataclass(frozen=True)
class ConvictionComponents:
    relative_strength: Decimal
    catalyst_quality: Decimal
    narrative_strength: Decimal
    liquidity: Decimal
    historical_evidence: Decimal
    risk_score: Decimal


@dataclass(frozen=True)
class ConvictionScore:
    score: Decimal
    components: ConvictionComponents
    explanation: str


def compute_liquidity_score(settings: Settings, snapshot: MarketSnapshot | None) -> Decimal:
    if snapshot is None:
        return Decimal("20")
    spread = snapshot.spread_bps
    penalty_start = Decimal(str(settings.alpha_liquidity_spread_penalty_bps))
    max_spread = Decimal(str(settings.max_spread_bps))
    if spread >= max_spread:
        return Decimal("10")
    if spread <= penalty_start:
        return Decimal("90")
    ratio = (spread - penalty_start) / (max_spread - penalty_start)
    return max(Decimal("10"), Decimal("90") - (ratio * Decimal("80")))


def compute_conviction_score(
    settings: Settings,
    *,
    relative_strength: Decimal,
    catalyst_quality: Decimal,
    narrative_strength: Decimal,
    liquidity: Decimal,
    historical_evidence: Decimal,
    risk_score: Decimal,
    market: str,
) -> ConvictionScore:
    """Composite conviction 0-100. Risk is inverted (lower rug risk = higher contribution)."""
    risk_contribution = max(Decimal("0"), Decimal("100") - risk_score)
    components = ConvictionComponents(
        relative_strength=relative_strength,
        catalyst_quality=catalyst_quality,
        narrative_strength=narrative_strength,
        liquidity=liquidity,
        historical_evidence=historical_evidence,
        risk_score=risk_score,
    )
    weighted = (
        relative_strength * Decimal(str(settings.alpha_conviction_weight_relative_strength))
        + catalyst_quality * Decimal(str(settings.alpha_conviction_weight_catalyst))
        + narrative_strength * Decimal(str(settings.alpha_conviction_weight_narrative))
        + liquidity * Decimal(str(settings.alpha_conviction_weight_liquidity))
        + historical_evidence * Decimal(str(settings.alpha_conviction_weight_historical_evidence))
        + risk_contribution * Decimal(str(settings.alpha_conviction_weight_risk))
    )
    score = max(Decimal("0"), min(Decimal("100"), weighted))
    explanation = (
        f"{market} conviction {score:.1f}/100: "
        f"RS={relative_strength:.0f}, catalyst={catalyst_quality:.0f}, "
        f"narrative={narrative_strength:.0f}, liquidity={liquidity:.0f}, "
        f"evidence={historical_evidence:.0f}, risk={risk_score:.0f}."
    )
    return ConvictionScore(score=score, components=components, explanation=explanation)

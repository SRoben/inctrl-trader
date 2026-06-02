from dataclasses import dataclass
from decimal import Decimal

from app.ai.intelligence import AIIntelligenceContext
from app.asset_tiering import AssetTier
from app.config import Settings
from app.relative_strength import RelativeStrengthResult


@dataclass(frozen=True)
class NarrativeResult:
    narrative_id: str
    strength: Decimal
    label: str
    explanation: str


class NarrativeEngine:
    """Deterministic narrative classification — no AI-generated signals."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def classify(
        self,
        tier: AssetTier,
        relative_strength: RelativeStrengthResult,
        catalyst_score: Decimal,
    ) -> NarrativeResult:
        rs_ratio = relative_strength.asset_return - relative_strength.benchmark_return

        if tier.tier == 1 and rs_ratio > Decimal("0.02"):
            return NarrativeResult(
                narrative_id="blue_chip_momentum",
                strength=Decimal("85"),
                label="Blue-chip momentum",
                explanation=(
                    f"Core asset {tier.market} shows momentum vs "
                    f"{self._settings.alpha_benchmark_market}; prioritizes survival with growth."
                ),
            )
        if tier.tier == 1:
            return NarrativeResult(
                narrative_id="blue_chip_hold",
                strength=Decimal("70"),
                label="Blue-chip hold",
                explanation=(
                    f"{tier.market} is a core holding narrative with stable relative profile."
                ),
            )
        if tier.tier == 2 and rs_ratio > Decimal("0"):
            return NarrativeResult(
                narrative_id="alt_rotation",
                strength=Decimal("75"),
                label="Alt rotation",
                explanation=(
                    f"{tier.market} is outperforming benchmark in growth tier; "
                    "rotation candidate."
                ),
            )
        if catalyst_score >= Decimal("70"):
            return NarrativeResult(
                narrative_id="speculative_catalyst",
                strength=Decimal("60"),
                label="Speculative catalyst",
                explanation=f"{tier.market} shows catalyst activity but higher survival risk.",
            )
        return NarrativeResult(
            narrative_id="unclassified",
            strength=Decimal("40"),
            label="Unclassified",
            explanation=f"{tier.market} lacks a strong deterministic narrative; low priority.",
        )

    def apply_ai_adjustment(
        self,
        narrative: NarrativeResult,
        market: str,
        ai_ctx: AIIntelligenceContext,
    ) -> NarrativeResult:
        if not ai_ctx.enabled:
            return narrative

        delta = ai_ctx.narrative_delta_by_market.get(market, Decimal("0"))
        if delta == 0 and market not in ai_ctx.narrative_type_by_market:
            return narrative

        new_strength = max(Decimal("0"), min(Decimal("100"), narrative.strength + delta))
        narrative_id = ai_ctx.narrative_type_by_market.get(market, narrative.narrative_id)
        if delta > 0:
            label = f"{narrative.label} + AI boost"
        elif delta < 0:
            label = f"{narrative.label} + AI caution"
        else:
            label = narrative.label

        explanation = (
            f"{narrative.explanation} | AI narrative adjustment {delta:+.1f} "
            f"→ strength {new_strength:.1f} ({narrative_id})."
        )
        return NarrativeResult(
            narrative_id=narrative_id,
            strength=new_strength,
            label=label,
            explanation=explanation,
        )

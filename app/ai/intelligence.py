"""Aggregate accepted AI classifications for deterministic scoring."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.models import AIClassificationOutput
from app.config import Settings
from app.models import AIClassification

NARRATIVE_TYPE_TO_ID = {
    "ETF": "institutional_adoption",
    "institutional_adoption": "institutional_adoption",
    "regulation": "regulatory_risk",
    "exchange_listing": "exchange_listing",
    "ecosystem_launch": "ecosystem_launch",
    "AI": "ai_narrative",
    "gaming": "gaming_narrative",
    "meme": "meme_narrative",
    "macro_liquidity": "macro_liquidity",
    "unknown": "unclassified",
}


@dataclass(frozen=True)
class AIIntelligenceContext:
    enabled: bool
    active_count: int
    opportunity_multiplier: Decimal
    reinforce_risk_off: bool
    narrative_delta_by_market: dict[str, Decimal]
    narrative_type_by_market: dict[str, str]
    explanation: str

    @staticmethod
    def disabled() -> "AIIntelligenceContext":
        return AIIntelligenceContext(
            enabled=False,
            active_count=0,
            opportunity_multiplier=Decimal("1"),
            reinforce_risk_off=False,
            narrative_delta_by_market={},
            narrative_type_by_market={},
            explanation="AI intelligence disabled; no adjustments applied.",
        )


class AIIntelligenceAggregator:
    """Turn stored classifications into bounded scoring adjustments."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def load_active(
        self,
        session: AsyncSession,
        *,
        limit: int = 50,
    ) -> list[AIClassification]:
        if not self._settings.ai_enabled:
            return []

        now = datetime.now(UTC)
        max_age = timedelta(minutes=self._settings.ai_max_context_age_minutes)
        min_created = now - max_age

        rows = await session.execute(
            select(AIClassification)
            .where(
                AIClassification.accepted.is_(True),
                AIClassification.created_utc >= min_created,
                (AIClassification.expires_utc.is_(None)) | (AIClassification.expires_utc > now),
            )
            .order_by(AIClassification.created_utc.desc())
            .limit(limit)
        )
        return list(rows.scalars())

    def build_context(self, rows: list[AIClassification]) -> AIIntelligenceContext:
        if not self._settings.ai_enabled:
            return AIIntelligenceContext.disabled()

        if not rows:
            return AIIntelligenceContext(
                enabled=True,
                active_count=0,
                opportunity_multiplier=Decimal("1"),
                reinforce_risk_off=False,
                narrative_delta_by_market={},
                narrative_type_by_market={},
                explanation="AI enabled; no active accepted classifications.",
            )

        min_conf = Decimal(str(self._settings.ai_min_confidence))
        multiplier = Decimal("1")
        reinforce_risk_off = False
        narrative_delta: dict[str, Decimal] = {}
        narrative_type_by_market: dict[str, str] = {}
        notes: list[str] = []

        for row in rows:
            try:
                classification = AIClassificationOutput.model_validate(row.classification_json)
            except Exception:
                continue

            confidence = Decimal(str(classification.confidence))
            if confidence < min_conf:
                continue

            weight = confidence
            urgency_scale = {
                "low": Decimal("0.5"),
                "medium": Decimal("1"),
                "high": Decimal("1.25"),
            }[classification.urgency]

            if classification.macro_view == "risk_off":
                reinforce_risk_off = True
                multiplier *= Decimal("1") - (Decimal("0.10") * weight * urgency_scale)
                notes.append(f"risk_off({confidence:.2f})")
            elif classification.macro_view == "risk_on":
                multiplier *= Decimal("1") + (Decimal("0.05") * weight * urgency_scale)
                notes.append(f"risk_on({confidence:.2f})")

            if classification.crypto_impact == "bearish":
                multiplier *= Decimal("1") - (Decimal("0.08") * weight)
                notes.append(f"bearish({confidence:.2f})")
            elif classification.crypto_impact == "bullish":
                multiplier *= Decimal("1") + (Decimal("0.06") * weight * urgency_scale)
                notes.append(f"bullish({confidence:.2f})")

            narrative_id = NARRATIVE_TYPE_TO_ID.get(
                classification.narrative_type,
                "unclassified",
            )
            delta = self._narrative_delta(classification)
            for asset in classification.affected_assets:
                market = asset if asset.endswith("-EUR") else f"{asset}-EUR"
                narrative_delta[market] = narrative_delta.get(market, Decimal("0")) + delta
                narrative_type_by_market[market] = narrative_id

            if row.raw_input_json.get("asset"):
                market = str(row.raw_input_json["asset"]).upper()
                if not market.endswith("-EUR") and "-" not in market:
                    market = f"{market}-EUR"
                narrative_delta[market] = narrative_delta.get(market, Decimal("0")) + delta
                narrative_type_by_market[market] = narrative_id

        multiplier = max(Decimal("0.50"), min(Decimal("1.15"), multiplier))

        return AIIntelligenceContext(
            enabled=True,
            active_count=len(rows),
            opportunity_multiplier=multiplier,
            reinforce_risk_off=reinforce_risk_off,
            narrative_delta_by_market=narrative_delta,
            narrative_type_by_market=narrative_type_by_market,
            explanation=(
                f"AI intelligence from {len(rows)} classification(s); "
                f"multiplier={multiplier:.3f}, reinforce_risk_off={reinforce_risk_off}. "
                f"Signals: {', '.join(notes[:6]) or 'none'}."
            ),
        )

    @staticmethod
    def _narrative_delta(classification: AIClassificationOutput) -> Decimal:
        confidence = Decimal(str(classification.confidence))
        if classification.crypto_impact == "bullish":
            base = Decimal("12")
        elif classification.crypto_impact == "bearish":
            base = Decimal("-10")
        else:
            base = Decimal("0")
        urgency_scale = {"low": Decimal("0.5"), "medium": Decimal("1"), "high": Decimal("1.2")}[
            classification.urgency
        ]
        return (base * confidence * urgency_scale).quantize(Decimal("0.01"))

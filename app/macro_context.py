from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import AIClassificationService
from app.config import Settings
from app.models import MacroContextEvent, MacroEvent

IMPACT_HINTS = frozenset({
    "bullish_crypto",
    "bearish_crypto",
    "risk_on",
    "risk_off",
    "neutral",
})

MACRO_CATEGORIES = frozenset({
    "fed",
    "cpi",
    "ppi",
    "jobs",
    "tariffs",
    "geopolitics",
    "etf_flows",
})


@dataclass(frozen=True)
class MacroContext:
    composite_sentiment: Decimal
    composite_risk_impact: Decimal
    risk_off: bool
    event_count: int
    active_events: tuple[dict, ...]
    by_category: dict[str, dict[str, str]]
    explanation: str
    opportunity_multiplier: Decimal = Decimal("1")
    ai_reinforced_risk_off: bool = False
    ai_explanation: str = ""


class MacroContextService:
    """Manual macro ingestion and composite risk context."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def ingest_manual(
        self,
        *,
        headline: str,
        source: str,
        region: str,
        impact_hint: str,
        confidence: Decimal,
        expires_minutes: int | None = None,
        payload_json: dict | None = None,
    ) -> MacroContextEvent:
        hint = impact_hint.lower().strip()
        if hint not in IMPACT_HINTS:
            raise ValueError(f"unsupported impact_hint: {impact_hint}")

        now = datetime.now(UTC)
        expires = (
            now + timedelta(minutes=expires_minutes)
            if expires_minutes is not None
            else None
        )
        row = MacroContextEvent(
            headline=headline,
            source=source,
            region=region,
            impact_hint=hint,
            confidence=confidence,
            expires_utc=expires,
            ingested_utc=now,
            payload_json=payload_json or {},
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def ingest(
        self,
        *,
        category: str,
        title: str,
        sentiment_score: Decimal,
        risk_impact: Decimal,
        source: str,
        event_date: datetime,
        payload_json: dict | None = None,
    ) -> MacroEvent:
        category = category.lower().strip()
        if category not in MACRO_CATEGORIES:
            raise ValueError(f"unsupported macro category: {category}")

        row = MacroEvent(
            category=category,
            title=title,
            sentiment_score=sentiment_score,
            risk_impact=risk_impact,
            source=source,
            event_date=event_date,
            ingested_utc=datetime.now(UTC),
            payload_json=payload_json or {},
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def build_context(self, limit: int = 50) -> MacroContext:
        now = datetime.now(UTC)
        rows = await self._session.execute(
            select(MacroContextEvent)
            .where(
                (MacroContextEvent.expires_utc.is_(None))
                | (MacroContextEvent.expires_utc > now)
            )
            .order_by(MacroContextEvent.ingested_utc.desc())
            .limit(limit)
        )
        events = list(rows.scalars())

        if not events:
            legacy = await self._legacy_context(limit)
            if legacy.event_count > 0:
                return await self._apply_ai_context(legacy)
            neutral = MacroContext(
                composite_sentiment=Decimal("0"),
                composite_risk_impact=Decimal("0"),
                risk_off=False,
                event_count=0,
                active_events=(),
                by_category={},
                explanation="No macro events ingested; neutral macro context.",
                opportunity_multiplier=Decimal("1"),
            )
            return await self._apply_ai_context(neutral)

        risk_off_hints = set(self._settings.macro_risk_off_impact_hints_list)
        weighted_risk = Decimal("0")
        weighted_conf = Decimal("0")
        total_weight = Decimal("0")
        active: list[dict] = []

        for event in events:
            weight = event.confidence
            hint_score = self._hint_score(event.impact_hint)
            weighted_risk += hint_score * weight
            weighted_conf += event.confidence
            total_weight += weight
            active.append(
                {
                    "headline": event.headline,
                    "source": event.source,
                    "region": event.region,
                    "impact_hint": event.impact_hint,
                    "confidence": str(event.confidence),
                    "ingested_utc": event.ingested_utc.isoformat(),
                }
            )

        avg_risk = weighted_risk / total_weight if total_weight else Decimal("0")
        avg_conf = weighted_conf / Decimal(len(events))
        threshold = Decimal(str(self._settings.macro_risk_off_sentiment_threshold))
        hint_risk_off = any(event.impact_hint in risk_off_hints for event in events)
        risk_off = hint_risk_off or avg_risk < threshold
        risk_off_mult = str(self._settings.regime_risk_off_opportunity_multiplier)
        multiplier = Decimal(risk_off_mult) if risk_off else Decimal("1")

        explanation = (
            f"Macro context from {len(events)} active event(s): "
            f"risk_score={avg_risk:.2f}, avg_confidence={avg_conf:.2f}, risk_off={risk_off}, "
            f"opportunity multiplier {multiplier:.2f}."
        )
        base = MacroContext(
            composite_sentiment=avg_risk,
            composite_risk_impact=abs(avg_risk),
            risk_off=risk_off,
            event_count=len(events),
            active_events=tuple(active),
            by_category={event["impact_hint"]: event for event in active},
            explanation=explanation,
            opportunity_multiplier=multiplier,
        )
        return await self._apply_ai_context(base)

    async def _legacy_context(self, limit: int) -> MacroContext:
        rows = await self._session.execute(
            select(MacroEvent).order_by(MacroEvent.event_date.desc()).limit(limit)
        )
        events = list(rows.scalars())
        if not events:
            return MacroContext(
                composite_sentiment=Decimal("0"),
                composite_risk_impact=Decimal("0"),
                risk_off=False,
                event_count=0,
                active_events=(),
                by_category={},
                explanation="No macro events.",
                opportunity_multiplier=Decimal("1"),
            )
        sentiment = sum(event.sentiment_score for event in events) / Decimal(len(events))
        risk = sum(event.risk_impact for event in events) / Decimal(len(events))
        threshold = Decimal(str(self._settings.macro_risk_off_sentiment_threshold))
        risk_off = sentiment <= threshold or risk >= Decimal("0.6")
        multiplier = (
            Decimal(str(self._settings.regime_risk_off_opportunity_multiplier))
            if risk_off
            else Decimal("1")
        )
        return await self._apply_ai_context(
            MacroContext(
                composite_sentiment=sentiment,
                composite_risk_impact=risk,
                risk_off=risk_off,
                event_count=len(events),
                active_events=(),
                by_category={
                    event.category: {"title": event.title} for event in events[:5]
                },
                explanation=f"Legacy macro context from {len(events)} events.",
                opportunity_multiplier=multiplier,
            )
        )

    async def _apply_ai_context(self, context: MacroContext) -> MacroContext:
        ai_service = AIClassificationService(self._session, self._settings)
        ai_ctx = await ai_service.build_intelligence_context()
        if not ai_ctx.enabled or ai_ctx.active_count == 0:
            return context

        risk_off = context.risk_off or ai_ctx.reinforce_risk_off
        multiplier = context.opportunity_multiplier * ai_ctx.opportunity_multiplier
        if ai_ctx.reinforce_risk_off and not context.risk_off:
            risk_off_mult = Decimal(str(self._settings.regime_risk_off_opportunity_multiplier))
            multiplier = min(multiplier, risk_off_mult)

        explanation = (
            f"{context.explanation} | AI intel: {ai_ctx.explanation} "
            f"Combined multiplier {multiplier:.3f}."
        )
        return MacroContext(
            composite_sentiment=context.composite_sentiment,
            composite_risk_impact=context.composite_risk_impact,
            risk_off=risk_off,
            event_count=context.event_count,
            active_events=context.active_events,
            by_category=context.by_category,
            explanation=explanation,
            opportunity_multiplier=multiplier,
            ai_reinforced_risk_off=ai_ctx.reinforce_risk_off,
            ai_explanation=ai_ctx.explanation,
        )

    @staticmethod
    def _hint_score(impact_hint: str) -> Decimal:
        mapping = {
            "bullish_crypto": Decimal("0.8"),
            "risk_on": Decimal("0.6"),
            "neutral": Decimal("0"),
            "bearish_crypto": Decimal("-0.8"),
            "risk_off": Decimal("-0.9"),
        }
        return mapping.get(impact_hint, Decimal("0"))

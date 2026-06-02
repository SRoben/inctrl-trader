"""Resolve current macro event context for ranking."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.intelligence import AIIntelligenceContext
from app.config import Settings
from app.events.classifier import ClassifiedEvent, classify_headline
from app.events.store import HistoricalEventStore
from app.events.taxonomy import normalize_event_type


async def resolve_current_event_context(
    session: AsyncSession,
    settings: Settings,
    ai_ctx: AIIntelligenceContext,
) -> ClassifiedEvent:
    store = HistoricalEventStore(session)

    if ai_ctx.enabled and ai_ctx.active_count > 0:
        headline = ai_ctx.explanation or "Active AI macro classification"
        narrative = "risk_off" if ai_ctx.reinforce_risk_off else "macro"
        return classify_headline(headline, region="global", narrative_type=narrative)

    latest = await store.list_events(limit=1)
    if latest:
        event = latest[0]
        return ClassifiedEvent(
            event_type=event.event_type,
            headline=event.headline,
            region=event.region,
            narrative_tags=tuple(event.metadata_json.get("narrative_tags", [])),
            explanation="Using most recent stored historical event as macro context.",
        )

    return ClassifiedEvent(
        event_type=normalize_event_type("unknown"),
        headline="No stored historical events",
        region="global",
        narrative_tags=(),
        explanation="Neutral unknown event context — import events via POST /events/import.",
    )

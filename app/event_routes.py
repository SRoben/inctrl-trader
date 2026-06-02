from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import AIClassificationService
from app.config import Settings, get_settings
from app.database import get_session
from app.events.bootstrap import HistoricalEventBootstrapService
from app.events.classifier import ClassifiedEvent, classify_headline
from app.events.context import resolve_current_event_context
from app.events.impact import EventImpactEngine
from app.events.intelligence import EventIntelligenceService
from app.events.similarity import EventSimilarityEngine
from app.events.store import EventImportItem, HistoricalEventStore, parse_timestamp
from app.events.taxonomy import EVENT_TYPES, normalize_event_type

router = APIRouter(tags=["events"])


class EventImpactPayload(BaseModel):
    asset: str = Field(min_length=3)
    return_1d: float | None = None
    return_7d: float | None = None
    return_30d: float | None = None
    volatility_change: float | None = None
    drawdown: float | None = None


class EventImportRow(BaseModel):
    event_type: str = Field(min_length=1)
    headline: str = Field(min_length=1)
    source: str = Field(min_length=1)
    region: str = Field(default="global", min_length=1)
    event_timestamp: datetime
    metadata_json: dict = Field(default_factory=dict)
    impacts: list[EventImpactPayload] = Field(default_factory=list)


class EventImportRequest(BaseModel):
    events: list[EventImportRow] = Field(min_length=1)


class ClassifyEventRequest(BaseModel):
    headline: str = Field(min_length=1)
    region: str = Field(default="global", min_length=1)
    narrative_type: str | None = None


class BootstrapRequest(BaseModel):
    dry_run: bool = False


@router.post("/events/bootstrap")
async def bootstrap_events(
    body: BootstrapRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = HistoricalEventBootstrapService(session, settings)
    result = await service.run_bootstrap(dry_run=body.dry_run)
    if not body.dry_run:
        await session.commit()
    return result


@router.get("/events/bootstrap/status")
async def bootstrap_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = HistoricalEventBootstrapService(session, settings)
    status = await service.get_status()
    return {"status": "ok", **status.to_dict()}


@router.post("/events/import")
async def import_events(
    body: EventImportRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    store = HistoricalEventStore(session)
    items = [
        EventImportItem(
            event_type=row.event_type,
            headline=row.headline,
            source=row.source,
            region=row.region,
            event_timestamp=parse_timestamp(row.event_timestamp),
            metadata_json=row.metadata_json,
            impacts=tuple(impact.model_dump() for impact in row.impacts),
        )
        for row in body.events
    ]
    result = await store.import_events(items)
    await session.commit()
    return {"status": "ok", **result}


@router.post("/events/classify")
async def classify_event(body: ClassifyEventRequest) -> dict[str, Any]:
    classified = classify_headline(
        body.headline,
        region=body.region,
        narrative_type=body.narrative_type,
    )
    return {"status": "ok", "classification": classified.to_dict()}


@router.get("/events/types")
async def list_event_types() -> dict[str, Any]:
    return {
        "count": len(EVENT_TYPES),
        "event_types": sorted(EVENT_TYPES),
    }


@router.get("/events/history")
async def list_event_history(
    session: Annotated[AsyncSession, Depends(get_session)],
    event_type: str | None = None,
    region: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> dict[str, Any]:
    store = HistoricalEventStore(session)
    events = await store.list_events(event_type=event_type, region=region, limit=limit)
    return {"count": len(events), "events": [event.to_dict() for event in events]}


@router.get("/events/similar")
async def find_similar_events(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    headline: Annotated[str, Query(min_length=1)],
    region: str = "global",
    event_type: str | None = None,
    narrative_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] | None = None,
) -> dict[str, Any]:
    if event_type:
        current = ClassifiedEvent(
            event_type=normalize_event_type(event_type),
            headline=headline,
            region=region.strip().lower() or "global",
            narrative_tags=((narrative_type or "").strip().lower(),)
            if narrative_type
            else (),
            explanation=f"Explicit event_type {normalize_event_type(event_type)}.",
        )
    else:
        current = classify_headline(
            headline,
            region=region,
            narrative_type=narrative_type,
        )
    engine = EventSimilarityEngine(session, settings)
    matches = await engine.find_similar(current, limit=limit)
    return {
        "current": current.to_dict(),
        "count": len(matches),
        "similar": [match.to_dict() for match in matches],
    }


@router.get("/events/impact")
async def get_event_impact(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    event_type: Annotated[str, Query(min_length=1)],
    asset: Annotated[str, Query(min_length=3)],
    horizon_days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> dict[str, Any]:
    engine = EventImpactEngine(session, settings)
    stats = await engine.calculate(
        normalize_event_type(event_type),
        asset=asset,
        horizon_days=horizon_days,
    )
    return {"status": "ok", "impact": stats.to_dict()}


@router.get("/events/intelligence")
async def get_event_intelligence(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    asset: Annotated[str, Query(min_length=3)],
    headline: str | None = None,
    region: str = "global",
    horizon_days: Annotated[int, Query(ge=1, le=90)] | None = None,
) -> dict[str, Any]:
    if headline:
        current = classify_headline(headline, region=region)
    else:
        ai_service = AIClassificationService(session, settings)
        ai_ctx = await ai_service.build_intelligence_context()
        current = await resolve_current_event_context(session, settings, ai_ctx)

    service = EventIntelligenceService(session, settings)
    intel = await service.analyze(current, asset=asset, horizon_days=horizon_days)
    payload = intel.to_dict()
    payload.pop("asset", None)
    return {"status": "ok", "intelligence": payload, "current_event": current.to_dict()}

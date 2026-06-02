from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.decision_analytics import DecisionAnalyticsService

router = APIRouter(tags=["decisions"])


@router.get("/decisions/latest")
async def get_latest_decision(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = DecisionAnalyticsService(session, settings)
    row = await service.get_latest()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No decision analytics recorded yet",
        )
    candidates = await service.get_candidates_for_decision(row.decision_id)
    return {
        "decision": service.analytics_to_dict(row),
        "candidates": [service.candidate_to_dict(c) for c in candidates],
    }


@router.get("/decisions/analytics")
async def get_decisions_analytics_summary(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    return await DecisionAnalyticsService(session, settings).build_summary()


@router.get("/decisions/candidates/latest")
async def get_latest_decision_candidates(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    limit: int = 50,
) -> dict[str, Any]:
    service = DecisionAnalyticsService(session, settings)
    candidates = await service.get_latest_candidates(limit=min(max(limit, 1), 200))
    latest = await service.get_latest()
    return {
        "decision_id": latest.decision_id if latest else None,
        "count": len(candidates),
        "candidates": [service.candidate_to_dict(c) for c in candidates],
    }


@router.get("/decisions/{decision_id}")
async def get_decision_analytics(
    decision_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = DecisionAnalyticsService(session, settings)
    row = await service.get_by_decision_id(decision_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No analytics for decision {decision_id}",
        )
    candidates = await service.get_candidates_for_decision(decision_id)
    return {
        "decision": service.analytics_to_dict(row),
        "candidates": [service.candidate_to_dict(c) for c in candidates],
    }

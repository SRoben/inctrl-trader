from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.models import AIClassificationInput
from app.ai.service import AIClassificationService
from app.config import Settings, get_settings
from app.correlation import get_correlation_id
from app.database import get_session

router = APIRouter(tags=["ai-intelligence"])


class AIClassifyRequest(BaseModel):
    headline: str = Field(min_length=1, max_length=512)
    body: str | None = Field(default=None, max_length=8000)
    source: str = Field(min_length=1, max_length=128)
    region: str = Field(min_length=1, max_length=32)
    asset: str | None = Field(default=None, max_length=32)


@router.post("/ai/classify")
async def classify_context(
    body: AIClassifyRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    correlation_id = get_correlation_id() or "ai-classify"
    service = AIClassificationService(session, settings)
    try:
        item = AIClassificationInput(
            headline=body.headline,
            body=body.body,
            source=body.source,
            region=body.region,
            asset=body.asset,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    result = await service.classify(item, correlation_id=correlation_id)
    await session.commit()
    return result.to_public_dict()


@router.get("/ai/classifications/latest")
async def latest_classifications(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    limit: int = 20,
) -> dict[str, Any]:
    service = AIClassificationService(session, settings)
    rows = await service.latest_classifications(limit=min(max(limit, 1), 100))
    return {"count": len(rows), "classifications": rows}


@router.get("/ai/status")
async def ai_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = AIClassificationService(session, settings)
    return await service.build_status()

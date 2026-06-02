from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit_service import AuditLogService
from app.config import Settings, get_settings
from app.correlation import get_correlation_id
from app.database import get_session

router = APIRouter(prefix="/audit", tags=["audit"])

_DEV_ENVIRONMENTS = frozenset({"local", "dev"})


class AuditTestRequest(BaseModel):
    event_type: str = Field(min_length=1)
    event_source: str = Field(min_length=1)
    payload_json: dict[str, Any]


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    correlation_id: str
    event_type: str
    event_source: str
    created_utc: datetime


def require_dev_environment(
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    if settings.environment not in _DEV_ENVIRONMENTS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


@router.post(
    "/test",
    response_model=AuditLogResponse,
    dependencies=[Depends(require_dev_environment)],
)
async def create_test_audit_log(
    body: AuditTestRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AuditLogResponse:
    correlation_id = get_correlation_id()
    if not correlation_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="correlation_id unavailable",
        )

    service = AuditLogService(session)
    audit_log = await service.record_event(
        correlation_id=correlation_id,
        event_type=body.event_type,
        event_source=body.event_source,
        payload_json=body.payload_json,
    )
    return AuditLogResponse.model_validate(audit_log)

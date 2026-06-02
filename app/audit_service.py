from sqlalchemy.ext.asyncio import AsyncSession

from app.audit_repository import insert_audit_log
from app.models import AuditLog


class AuditLogService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_event(
        self,
        *,
        correlation_id: str,
        event_type: str,
        event_source: str,
        payload_json: dict,
    ) -> AuditLog:
        if not correlation_id:
            raise ValueError("correlation_id is required")

        return await insert_audit_log(
            self._session,
            correlation_id=correlation_id,
            event_type=event_type,
            event_source=event_source,
            payload_json=payload_json,
        )

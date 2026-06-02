from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


async def insert_audit_log(
    session: AsyncSession,
    *,
    correlation_id: str,
    event_type: str,
    event_source: str,
    payload_json: dict,
) -> AuditLog:
    audit_log = AuditLog(
        correlation_id=correlation_id,
        event_type=event_type,
        event_source=event_source,
        payload_json=payload_json,
    )
    session.add(audit_log)
    await session.flush()
    await session.refresh(audit_log)
    return audit_log

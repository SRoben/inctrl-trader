import uuid
from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.main import app
from app.middleware import CORRELATION_ID_HEADER
from app.models import AuditLog


@pytest.mark.asyncio
async def test_missing_event_type_returns_validation_error() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/audit/test",
            json={
                "event_source": "test-suite",
                "payload_json": {"action": "verify"},
            },
        )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_missing_payload_json_returns_validation_error() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/audit/test",
            json={
                "event_type": "test_event",
                "event_source": "test-suite",
            },
        )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_happy_flow_writes_audit_log(db_session: AsyncSession) -> None:
    async with audit_client(db_session) as client:
        response = await client.post(
            "/audit/test",
            json={
                "event_type": "test_event",
                "event_source": "test-suite",
                "payload_json": {"action": "verify", "ok": True},
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["event_type"] == "test_event"
    assert body["event_source"] == "test-suite"
    assert body["correlation_id"] == response.headers[CORRELATION_ID_HEADER]

    result = await db_session.execute(
        select(AuditLog).where(AuditLog.id == uuid.UUID(body["id"]))
    )
    stored = result.scalar_one()
    assert stored.correlation_id == body["correlation_id"]
    assert stored.payload_json == {"action": "verify", "ok": True}


@pytest.mark.asyncio
async def test_correlation_id_from_header_is_persisted(db_session: AsyncSession) -> None:
    incoming = "550e8400-e29b-41d4-a716-446655440000"

    async with audit_client(db_session) as client:
        response = await client.post(
            "/audit/test",
            headers={CORRELATION_ID_HEADER: incoming},
            json={
                "event_type": "test_event",
                "event_source": "test-suite",
                "payload_json": {"source": "header"},
            },
        )

    assert response.status_code == 200
    assert response.json()["correlation_id"] == incoming

    result = await db_session.execute(
        select(AuditLog).where(AuditLog.id == uuid.UUID(response.json()["id"]))
    )
    assert result.scalar_one().correlation_id == incoming


@pytest.mark.asyncio
async def test_generated_correlation_id_is_persisted(db_session: AsyncSession) -> None:
    async with audit_client(db_session) as client:
        response = await client.post(
            "/audit/test",
            json={
                "event_type": "test_event",
                "event_source": "test-suite",
                "payload_json": {"source": "generated"},
            },
        )

    assert response.status_code == 200
    correlation_id = response.json()["correlation_id"]
    uuid.UUID(correlation_id)

    result = await db_session.execute(
        select(AuditLog).where(AuditLog.id == uuid.UUID(response.json()["id"]))
    )
    assert result.scalar_one().correlation_id == correlation_id


@asynccontextmanager
async def audit_client(db_session: AsyncSession):
    async def override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()

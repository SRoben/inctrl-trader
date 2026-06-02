import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.middleware import CORRELATION_ID_HEADER


@pytest.mark.asyncio
async def test_correlation_id_generated() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/health/ping")

    correlation_id = response.headers.get(CORRELATION_ID_HEADER)
    assert correlation_id is not None
    uuid.UUID(correlation_id)


@pytest.mark.asyncio
async def test_incoming_correlation_id_preserved() -> None:
    incoming = "550e8400-e29b-41d4-a716-446655440000"

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/health/ping",
            headers={CORRELATION_ID_HEADER: incoming},
        )

    assert response.headers.get(CORRELATION_ID_HEADER) == incoming


@pytest.mark.asyncio
async def test_response_contains_correlation_id() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/health/live")

    assert CORRELATION_ID_HEADER in response.headers
    assert response.headers[CORRELATION_ID_HEADER]

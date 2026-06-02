from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.paper_trading_worker import WorkerRunOnceResult
from app.trading_worker import reset_worker_runtime_for_tests


@pytest.fixture(autouse=True)
def _reset_worker_state() -> None:
    reset_worker_runtime_for_tests()


@pytest.mark.asyncio
async def test_worker_status_returns_200() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/worker/status")

    assert response.status_code == 200
    body = response.json()
    assert body["running"] is False
    assert body["scheduler_enabled"] is False
    assert body["scheduler_loop_running"] is False
    assert body["paper_only"] is True
    assert "worker_cycle_interval_seconds" in body
    assert "explanation" in body


@pytest.mark.asyncio
async def test_worker_start_returns_200() -> None:
    scheduler = MagicMock()
    scheduler.start = AsyncMock(return_value=True)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        with patch("app.worker_routes.get_worker_scheduler", return_value=scheduler):
            response = await client.post("/worker/start")

    assert response.status_code == 200
    scheduler.start.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_stop_returns_200() -> None:
    scheduler = MagicMock()
    scheduler.start = AsyncMock(return_value=True)
    scheduler.stop = AsyncMock(return_value=True)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        with patch("app.worker_routes.get_worker_scheduler", return_value=scheduler):
            await client.post("/worker/start")
            response = await client.post("/worker/stop")

    assert response.status_code == 200
    scheduler.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_run_once_returns_structured_response() -> None:
    mock_result = WorkerRunOnceResult(
        decision_id="dec-test",
        correlation_id="corr-test",
        status="idle",
        reason="insufficient_conviction",
        harvest_status="ok",
        harvested_markets=("BTC-EUR",),
        data_quality_global_ok=True,
        data_quality_reason=None,
        opportunity_count=1,
        paper_status="idle",
        paper_reason="insufficient_conviction",
        signals_evaluated=3,
    )
    mock_client = MagicMock()
    with (
        patch(
            "app.worker_routes.PaperTradingWorker.run_once",
            new_callable=AsyncMock,
            return_value=mock_result,
        ),
        patch("app.worker_routes.BitvavoClient") as client_cls,
    ):
        client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        client_cls.return_value.__aexit__ = AsyncMock(return_value=None)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post("/worker/run-once")

    assert response.status_code == 200
    body = response.json()
    assert body["decision_id"] == "dec-test"
    assert body["harvest_status"] == "ok"
    assert body["data_quality_global_ok"] is True
    assert body["opportunity_count"] == 1
    assert body["paper_status"] == "idle"
    assert body["signals_evaluated"] == 3


def test_openapi_includes_worker_routes() -> None:
    paths = app.openapi()["paths"]
    assert "/worker/status" in paths
    assert "/worker/run-once" in paths
    assert "/worker/start" in paths
    assert "/worker/stop" in paths

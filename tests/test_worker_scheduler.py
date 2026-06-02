import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import Settings
from app.main import app, lifespan
from app.worker_scheduler import WorkerScheduler, reset_worker_scheduler_for_tests


@pytest.fixture(autouse=True)
def _reset_scheduler_singleton() -> None:
    reset_worker_scheduler_for_tests()


@pytest.mark.asyncio
async def test_startup_starts_scheduler_when_enabled() -> None:
    from app import main as main_module

    scheduler = MagicMock()
    scheduler.start = AsyncMock(return_value=True)
    scheduler.stop = AsyncMock(return_value=True)
    previous = main_module.settings.worker_enabled
    main_module.settings.worker_enabled = True
    try:
        with patch("app.main.get_worker_scheduler", return_value=scheduler):
            async with lifespan(app):
                pass
    finally:
        main_module.settings.worker_enabled = previous

    scheduler.start.assert_awaited_once()
    scheduler.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_shutdown_stops_scheduler_gracefully() -> None:
    from app import main as main_module

    scheduler = MagicMock()
    scheduler.start = AsyncMock(return_value=True)
    scheduler.stop = AsyncMock(return_value=True)
    previous = main_module.settings.worker_enabled
    main_module.settings.worker_enabled = False
    try:
        with patch("app.main.get_worker_scheduler", return_value=scheduler):
            async with lifespan(app):
                pass
    finally:
        main_module.settings.worker_enabled = previous

    scheduler.start.assert_not_awaited()
    scheduler.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_scheduler_start_does_not_create_duplicate_loops() -> None:
    settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        worker_cycle_interval_seconds=3600,
    )
    scheduler = WorkerScheduler(settings)
    with patch.object(scheduler, "_run_cycle", new_callable=AsyncMock, return_value=None):
        started_first = await scheduler.start()
        await asyncio.sleep(0)
        started_second = await scheduler.start()
        await scheduler.stop()

    assert started_first is True
    assert started_second is False
    assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_shutdown_stops_running_scheduler_gracefully() -> None:
    settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        worker_cycle_interval_seconds=3600,
    )
    scheduler = WorkerScheduler(settings)
    cycle_started = asyncio.Event()
    release_cycle = asyncio.Event()

    async def slow_cycle() -> None:
        cycle_started.set()
        await release_cycle.wait()

    with patch.object(scheduler, "_run_cycle", side_effect=slow_cycle):
        await scheduler.start()
        await asyncio.wait_for(cycle_started.wait(), timeout=1.0)
        stop_task = asyncio.create_task(scheduler.stop())
        release_cycle.set()
        await asyncio.wait_for(stop_task, timeout=2.0)

    assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_run_cycle_runs_full_paper_pipeline() -> None:
    settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
    )
    scheduler = WorkerScheduler(settings)
    mock_result = MagicMock()
    mock_result.decision_id = "dec-1"
    mock_result.status = "idle"
    mock_result.reason = "below_threshold"
    mock_result.paper_status = "idle"
    mock_result.paper_reason = "below_threshold"

    mock_session = MagicMock()
    mock_session.commit = AsyncMock()
    mock_session.flush = AsyncMock()
    mock_session.add = MagicMock()

    mock_summary = MagicMock()
    mock_summary.to_dict.return_value = {"total_trades": 0}
    mock_summary.explanation = "test summary"

    mock_tracker = MagicMock()
    mock_tracker.compute_all = AsyncMock(return_value=[])

    mock_analytics = MagicMock()
    mock_analytics.build_summary = AsyncMock(return_value=mock_summary)

    mock_client = MagicMock()
    mock_client_cls = MagicMock()
    mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("app.worker_scheduler.async_session_maker") as session_maker,
        patch("app.worker_scheduler.PaperTradingWorker") as worker_cls,
        patch("app.worker_scheduler.BitvavoClient", mock_client_cls),
        patch("app.worker_scheduler.BenchmarkTracker", return_value=mock_tracker),
        patch(
            "app.worker_scheduler.PerformanceAnalyticsService",
            return_value=mock_analytics,
        ),
    ):
        session_maker.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        session_maker.return_value.__aexit__ = AsyncMock(return_value=None)
        worker_cls.return_value.run_once = AsyncMock(return_value=mock_result)

        await scheduler._run_cycle()

    worker_cls.return_value.run_once.assert_awaited_once()
    mock_tracker.compute_all.assert_awaited_once_with(persist=True)
    mock_analytics.build_summary.assert_awaited_once()
    mock_session.add.assert_called_once()
    mock_session.commit.assert_awaited_once()

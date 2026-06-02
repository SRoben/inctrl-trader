"""Background scheduler for local paper-trading worker cycles."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.benchmark_tracker import BenchmarkTracker
from app.config import Settings
from app.database import async_session_maker
from app.exchanges.bitvavo import BitvavoClient
from app.models import PerformanceSnapshot
from app.paper_trading_worker import PaperTradingWorker
from app.performance_analytics import PerformanceAnalyticsService
from app.trading_worker import TradingWorkerService

logger = structlog.get_logger(__name__)
_scheduler: "WorkerScheduler | None" = None


class WorkerScheduler:
    """Runs the paper worker cycle on a fixed interval."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._interval = float(settings.worker_cycle_interval_seconds)
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._lock = asyncio.Lock()
        self._worker_state = TradingWorkerService()

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def cycle_interval_seconds(self) -> float:
        return self._interval

    async def start(self) -> bool:
        async with self._lock:
            if self.is_running:
                return False
            self._stop_event = asyncio.Event()
            self._worker_state.set_scheduler_enabled(True)
            self._worker_state.start()
            self._task = asyncio.create_task(self._run_loop(), name="paper-worker-scheduler")
            return True

    async def stop(self) -> bool:
        async with self._lock:
            if not self.is_running:
                self._worker_state.set_scheduler_enabled(False)
                self._worker_state.stop()
                return False
            self._stop_event.set()
            task = self._task
            self._task = None
        assert task is not None
        await task
        self._worker_state.set_scheduler_enabled(False)
        self._worker_state.stop()
        return True

    async def _run_loop(self) -> None:
        logger.info("worker_scheduler.started", interval_seconds=self._interval)
        while not self._stop_event.is_set():
            try:
                await self._run_cycle()
            except Exception:
                logger.exception("worker_scheduler.cycle_failed")
            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._interval)
            except TimeoutError:
                continue
        logger.info("worker_scheduler.stopped")

    async def _run_cycle(self) -> None:
        async with async_session_maker() as session:
            correlation_id = f"worker-{uuid4()}"
            async with BitvavoClient(self._settings) as client:
                result = await PaperTradingWorker(session, self._settings).run_once(
                    correlation_id=correlation_id,
                    client=client,
                )
            self._worker_state.record_run(result)
            await self._update_performance(session)
            await session.commit()

    async def _update_performance(self, session: AsyncSession) -> None:
        tracker = BenchmarkTracker(session, self._settings)
        points = await tracker.compute_all(persist=True)
        benchmark_returns = {point.benchmark_name: point.return_pct for point in points}
        summary = await PerformanceAnalyticsService(session, self._settings).build_summary(
            benchmark_returns=benchmark_returns
        )
        session.add(
            PerformanceSnapshot(
                snapshot_type="worker_cycle",
                metrics_json=summary.to_dict(),
                explanation=summary.explanation,
                observed_utc=datetime.now(UTC),
            )
        )
        await session.flush()


def get_worker_scheduler(settings: Settings) -> WorkerScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = WorkerScheduler(settings)
    return _scheduler


def reset_worker_scheduler_for_tests() -> None:
    global _scheduler
    _scheduler = None

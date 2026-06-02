from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.correlation import get_correlation_id
from app.database import get_session
from app.exchanges.bitvavo import BitvavoClient
from app.paper_trading_worker import PaperTradingWorker
from app.trading_routes import _require_paper_enabled
from app.trading_worker import TradingWorkerService
from app.worker_scheduler import get_worker_scheduler

router = APIRouter(prefix="/worker", tags=["worker"])
_worker = TradingWorkerService()


class WorkerRunOnceResponse(BaseModel):
    decision_id: str | None = None
    correlation_id: str
    status: str
    reason: str
    harvest_status: str
    harvested_markets: list[str] = Field(default_factory=list)
    data_quality_global_ok: bool
    data_quality_reason: str | None = None
    opportunity_count: int = 0
    paper_status: str | None = None
    paper_reason: str | None = None
    market: str | None = None
    execution_status: str | None = None
    signals_evaluated: int = 0


@router.get("/status")
async def worker_status(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    scheduler = get_worker_scheduler(settings)
    return {
        **_worker.status().to_dict(),
        "scheduler_loop_running": scheduler.is_running,
        "worker_enabled": settings.worker_enabled,
        "worker_cycle_interval_seconds": settings.worker_cycle_interval_seconds,
        "paper_only": settings.trading_mode == "paper" and not settings.live_trading_enabled,
    }


@router.post("/start")
async def worker_start(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    scheduler = get_worker_scheduler(settings)
    started = await scheduler.start()
    return {
        **_worker.status().to_dict(),
        "scheduler_loop_running": scheduler.is_running,
        "scheduler_started": started,
    }


@router.post("/stop")
async def worker_stop(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    scheduler = get_worker_scheduler(settings)
    stopped = await scheduler.stop()
    return {
        **_worker.status().to_dict(),
        "scheduler_loop_running": scheduler.is_running,
        "scheduler_stopped": stopped,
    }


@router.post("/run-once", response_model=WorkerRunOnceResponse)
async def worker_run_once(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkerRunOnceResponse:
    _require_paper_enabled(settings)
    correlation_id = get_correlation_id()
    if not correlation_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="correlation_id unavailable",
        )
    async with BitvavoClient(settings) as client:
        result = await PaperTradingWorker(session, settings).run_once(
            correlation_id=correlation_id,
            client=client,
        )
    _worker.record_run(result)
    return WorkerRunOnceResponse(**result.to_dict())

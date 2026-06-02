from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api import api_router
from app.config import get_settings
from app.logging_config import configure_logging
from app.middleware import CorrelationIdMiddleware
from app.worker_scheduler import get_worker_scheduler

settings = get_settings()
logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    logger.info("application_started", environment=settings.environment)
    scheduler = get_worker_scheduler(settings)
    scheduler_started = False
    if settings.worker_enabled:
        scheduler_started = await scheduler.start()
        logger.info(
            "worker_scheduler_startup",
            enabled=True,
            started=scheduler_started,
            interval_seconds=settings.worker_cycle_interval_seconds,
        )
    try:
        yield
    finally:
        if scheduler_started or scheduler.is_running:
            stopped = await scheduler.stop()
            logger.info("worker_scheduler_shutdown", stopped=stopped)


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(api_router)

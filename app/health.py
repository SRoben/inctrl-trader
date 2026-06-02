from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.database import check_database_connection

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/ping")
async def ping_health() -> dict[str, str]:
    return {"status": "pong"}


@router.get("/live")
async def live_health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready_health():
    if await check_database_connection():
        return {"status": "ready"}
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "not_ready", "reason": "database_unavailable"},
    )

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import PaperTrade


@dataclass(frozen=True)
class OvertradingGuardResult:
    ok: bool
    reason: str


async def check_overtrading(
    session: AsyncSession,
    settings: Settings,
    *,
    market: str | None = None,
    now: datetime | None = None,
) -> OvertradingGuardResult:
    now = now or datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    daily_count = await session.scalar(
        select(func.count(PaperTrade.id)).where(PaperTrade.created_utc >= day_start)
    )
    if daily_count is not None and daily_count >= settings.max_trades_per_day:
        return OvertradingGuardResult(ok=False, reason="max_trades_per_day_exceeded")

    if market is not None:
        asset_count = await session.scalar(
            select(func.count(PaperTrade.id)).where(
                PaperTrade.created_utc >= day_start,
                PaperTrade.market == market,
            )
        )
        if asset_count is not None and asset_count >= settings.max_trades_per_asset_per_day:
            return OvertradingGuardResult(ok=False, reason="max_trades_per_asset_per_day_exceeded")

    return OvertradingGuardResult(ok=True, reason="ok")

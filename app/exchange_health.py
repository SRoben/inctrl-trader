import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.exchanges.bitvavo import BitvavoClient
from app.models import ExchangeHealthEvent


@dataclass(frozen=True)
class ExchangeHealthStatus:
    exchange: str
    healthy: bool
    degraded: bool
    latency_ms: int | None
    recent_failures: int
    timeout_count: int
    rate_limit_count: int
    score_multiplier: Decimal
    reason: str
    explanation: str
    observed_utc: datetime


async def check_exchange_health(
    session: AsyncSession,
    settings: Settings,
    client: BitvavoClient,
) -> ExchangeHealthStatus:
    started = time.perf_counter()
    observed = datetime.now(UTC)
    reason = "ok"
    healthy = True
    degraded = False
    latency_ms: int | None = None

    try:
        await client.get_time()
        latency_ms = int((time.perf_counter() - started) * 1000)
        if latency_ms > settings.max_exchange_latency_ms:
            healthy = False
            reason = "exchange_latency_exceeded"
        elif latency_ms > settings.exchange_degraded_latency_ms:
            degraded = True
            reason = "exchange_degraded"
    except TimeoutError:
        healthy = False
        reason = "exchange_timeout"
    except Exception as exc:
        healthy = False
        reason = f"exchange_unreachable:{exc.__class__.__name__}"

    recent = await _recent_health_counts(session, client.exchange_name)
    score = Decimal("1")
    if not healthy:
        score = Decimal("0")
    elif degraded:
        score = Decimal(str(settings.exchange_score_multiplier_degraded))

    explanation = (
        f"Exchange {client.exchange_name}: healthy={healthy}, degraded={degraded}, "
        f"latency={latency_ms}ms, score multiplier {score:.2f}."
    )
    status = ExchangeHealthStatus(
        exchange=client.exchange_name,
        healthy=healthy,
        degraded=degraded,
        latency_ms=latency_ms,
        recent_failures=recent["failures"],
        timeout_count=recent["timeouts"],
        rate_limit_count=recent["rate_limits"],
        score_multiplier=score,
        reason=reason,
        explanation=explanation,
        observed_utc=observed,
    )
    session.add(
        ExchangeHealthEvent(
            exchange=status.exchange,
            healthy=status.healthy,
            latency_ms=status.latency_ms,
            reason=status.reason,
        )
    )
    await session.flush()
    return status


async def _recent_health_counts(session: AsyncSession, exchange: str) -> dict[str, int]:
    since = datetime.now(UTC) - timedelta(hours=24)
    rows = await session.execute(
        select(ExchangeHealthEvent).where(
            ExchangeHealthEvent.exchange == exchange,
            ExchangeHealthEvent.created_utc >= since,
        )
    )
    failures = 0
    timeouts = 0
    rate_limits = 0
    for row in rows.scalars():
        if not row.healthy:
            failures += 1
        if "timeout" in row.reason.lower():
            timeouts += 1
        if "rate" in row.reason.lower():
            rate_limits += 1
    return {"failures": failures, "timeouts": timeouts, "rate_limits": rate_limits}


class ExchangeHealthService:
    """Track Bitvavo API health and derive opportunity score multipliers."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def check(self, client: BitvavoClient) -> ExchangeHealthStatus:
        return await check_exchange_health(self._session, self._settings, client)

    async def latest_status(self, exchange: str = "bitvavo") -> ExchangeHealthStatus | None:
        row = await self._session.scalar(
            select(ExchangeHealthEvent)
            .where(ExchangeHealthEvent.exchange == exchange)
            .order_by(ExchangeHealthEvent.created_utc.desc())
        )
        if row is None:
            return None
        recent = await _recent_health_counts(self._session, exchange)
        degraded = (
            row.latency_ms is not None
            and row.latency_ms > self._settings.exchange_degraded_latency_ms
        )
        healthy = row.healthy
        score = Decimal("1")
        if not healthy:
            score = Decimal("0")
        elif degraded:
            score = Decimal(str(self._settings.exchange_score_multiplier_degraded))
        return ExchangeHealthStatus(
            exchange=row.exchange,
            healthy=healthy,
            degraded=degraded,
            latency_ms=row.latency_ms,
            recent_failures=recent["failures"],
            timeout_count=recent["timeouts"],
            rate_limit_count=recent["rate_limits"],
            score_multiplier=score,
            reason=row.reason,
            explanation=f"Latest stored health: {row.reason}.",
            observed_utc=row.created_utc,
        )

    def can_trade(self, status: ExchangeHealthStatus) -> bool:
        return status.healthy

    def should_block_paper(self, status: ExchangeHealthStatus) -> bool:
        return not status.healthy

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OrderIntent


class DuplicateIdempotencyKeyError(Exception):
    def __init__(self, idempotency_key: str) -> None:
        self.idempotency_key = idempotency_key
        super().__init__(f"Duplicate idempotency key: {idempotency_key}")


def build_idempotency_key(decision_id: str, market: str, side: str) -> str:
    return f"{decision_id}:{market}:{side}"


async def idempotency_key_exists(session: AsyncSession, idempotency_key: str) -> bool:
    result = await session.execute(
        select(OrderIntent.id).where(OrderIntent.idempotency_key == idempotency_key).limit(1)
    )
    return result.scalar_one_or_none() is not None


async def ensure_unique_idempotency_key(session: AsyncSession, idempotency_key: str) -> None:
    if await idempotency_key_exists(session, idempotency_key):
        raise DuplicateIdempotencyKeyError(idempotency_key)

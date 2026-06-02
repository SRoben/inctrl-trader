from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.idempotency import ensure_unique_idempotency_key
from app.models import OrderIntent


async def create_order_intent(
    session: AsyncSession,
    *,
    idempotency_key: str,
    decision_id: str,
    market: str,
    side: str,
    quantity: Decimal,
    expected_price: Decimal,
    max_slippage_bps: Decimal,
    execution_mode: str,
    status: str,
) -> OrderIntent:
    await ensure_unique_idempotency_key(session, idempotency_key)
    intent = OrderIntent(
        idempotency_key=idempotency_key,
        decision_id=decision_id,
        market=market,
        side=side,
        quantity=quantity,
        expected_price=expected_price,
        max_slippage_bps=max_slippage_bps,
        execution_mode=execution_mode,
        status=status,
    )
    session.add(intent)
    await session.flush()
    await session.refresh(intent)
    return intent


async def mark_order_intent_status(
    session: AsyncSession,
    intent: OrderIntent,
    status: str,
) -> OrderIntent:
    intent.status = status
    await session.flush()
    await session.refresh(intent)
    return intent

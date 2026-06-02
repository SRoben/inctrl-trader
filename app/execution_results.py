from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ExecutionResult


async def record_execution_result(
    session: AsyncSession,
    *,
    decision_id: str,
    idempotency_key: str,
    status: str,
    reason: str,
    simulated: bool,
    price: Decimal | None = None,
    quantity: Decimal | None = None,
    fee_eur: Decimal | None = None,
    slippage_bps: Decimal | None = None,
) -> ExecutionResult:
    result = ExecutionResult(
        decision_id=decision_id,
        idempotency_key=idempotency_key,
        status=status,
        reason=reason,
        simulated=simulated,
        price=price,
        quantity=quantity,
        fee_eur=fee_eur,
        slippage_bps=slippage_bps,
    )
    session.add(result)
    await session.flush()
    await session.refresh(result)
    return result

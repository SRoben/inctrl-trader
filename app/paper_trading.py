from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.execution_results import record_execution_result
from app.models import OrderIntent
from app.portfolio import apply_paper_trade


@dataclass(frozen=True)
class PaperExecutionOutcome:
    status: str
    reason: str
    price: Decimal | None
    quantity: Decimal | None
    fee_eur: Decimal | None
    slippage_bps: Decimal | None


class PaperTradingEngine:
    async def execute(
        self,
        session: AsyncSession,
        settings,
        *,
        intent: OrderIntent,
        correlation_id: str,
        fill_price: Decimal,
    ) -> PaperExecutionOutcome:
        fee_rate = Decimal(str(settings.paper_trade_fee_rate))
        fee_eur = (intent.quantity * fill_price * fee_rate).quantize(Decimal("0.00000001"))
        slippage_bps = (
            ((fill_price - intent.expected_price) / intent.expected_price) * Decimal("10000")
        ).quantize(Decimal("0.0001"))

        if slippage_bps > intent.max_slippage_bps:
            await record_execution_result(
                session,
                decision_id=intent.decision_id,
                idempotency_key=intent.idempotency_key,
                status="rejected",
                reason="slippage_exceeded",
                simulated=True,
            )
            return PaperExecutionOutcome(
                status="rejected",
                reason="slippage_exceeded",
                price=None,
                quantity=None,
                fee_eur=None,
                slippage_bps=slippage_bps,
            )

        await apply_paper_trade(
            session,
            settings,
            decision_id=intent.decision_id,
            correlation_id=correlation_id,
            market=intent.market,
            side=intent.side,
            quantity=intent.quantity,
            price=fill_price,
            fee_eur=fee_eur,
        )

        await record_execution_result(
            session,
            decision_id=intent.decision_id,
            idempotency_key=intent.idempotency_key,
            status="filled",
            reason="paper_fill",
            simulated=True,
            price=fill_price,
            quantity=intent.quantity,
            fee_eur=fee_eur,
            slippage_bps=slippage_bps,
        )

        return PaperExecutionOutcome(
            status="filled",
            reason="paper_fill",
            price=fill_price,
            quantity=intent.quantity,
            fee_eur=fee_eur,
            slippage_bps=slippage_bps,
        )

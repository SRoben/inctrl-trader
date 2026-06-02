import csv
import io
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PaperTrade, TaxExportRun, TradingDecision

TAX_CSV_COLUMNS = [
    "timestamp",
    "exchange",
    "pair",
    "side",
    "quantity",
    "price",
    "fee",
    "eur_value",
    "realized_pnl_estimate",
    "strategy_source",
    "decision_id",
    "correlation_id",
]


async def build_monthly_tax_csv(session: AsyncSession, month: str) -> str:
    year, month_num = month.split("-")
    start = datetime(int(year), int(month_num), 1, tzinfo=UTC)
    if int(month_num) == 12:
        end = datetime(int(year) + 1, 1, 1, tzinfo=UTC)
    else:
        end = datetime(int(year), int(month_num) + 1, 1, tzinfo=UTC)

    trades = await session.execute(
        select(PaperTrade)
        .where(PaperTrade.created_utc >= start, PaperTrade.created_utc < end)
        .order_by(PaperTrade.created_utc)
    )

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=TAX_CSV_COLUMNS)
    writer.writeheader()

    for trade in trades.scalars():
        decision = await session.scalar(
            select(TradingDecision).where(TradingDecision.decision_id == trade.decision_id)
        )
        eur_value = trade.quantity * trade.price
        writer.writerow(
            {
                "timestamp": trade.created_utc.isoformat(),
                "exchange": "bitvavo",
                "pair": trade.market,
                "side": trade.side,
                "quantity": str(trade.quantity),
                "price": str(trade.price),
                "fee": str(trade.fee_eur),
                "eur_value": str(eur_value),
                "realized_pnl_estimate": "0",
                "strategy_source": decision.strategy_name if decision else "",
                "decision_id": trade.decision_id,
                "correlation_id": trade.correlation_id,
            }
        )

    return buffer.getvalue()


async def export_monthly_tax_csv(session: AsyncSession, month: str) -> TaxExportRun:
    csv_content = await build_monthly_tax_csv(session, month)
    export_run = TaxExportRun(month=month, csv_content=csv_content, status="completed")
    session.add(export_run)
    await session.flush()
    await session.refresh(export_run)
    return export_run

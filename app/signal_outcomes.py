
from sqlalchemy.ext.asyncio import AsyncSession

from app.backtesting import STRATEGY_SMA_CROSS, TradeRecord
from app.models import SignalOutcome


async def persist_signal_outcomes(
    session: AsyncSession,
    *,
    run_id: str,
    market: str,
    timeframe: str,
    strategy: str,
    trades: tuple[TradeRecord, ...],
) -> int:
    stored = 0
    for trade in trades:
        session.add(
            SignalOutcome(
                run_id=run_id,
                strategy=strategy,
                market=market,
                timeframe=timeframe,
                side=trade.side,
                entry_price=trade.entry_price,
                exit_price=trade.exit_price,
                pnl_eur=trade.pnl_eur,
                candle_index=trade.candle_index,
                outcome_json={
                    "entry_price": str(trade.entry_price),
                    "exit_price": str(trade.exit_price) if trade.exit_price else None,
                    "pnl_eur": str(trade.pnl_eur) if trade.pnl_eur is not None else None,
                },
            )
        )
        stored += 1
    await session.flush()
    return stored


def default_strategy_name() -> str:
    return STRATEGY_SMA_CROSS

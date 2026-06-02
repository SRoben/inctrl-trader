from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import (
    AppMetadata,
    PaperPortfolioPosition,
    PaperPortfolioSnapshot,
    PaperTrade,
)

CASH_METADATA_KEY = "paper_cash_eur"


@dataclass(frozen=True)
class PortfolioState:
    cash_eur: Decimal
    positions: dict[str, PaperPortfolioPosition]
    total_value_eur: Decimal


async def get_or_init_cash(session: AsyncSession, settings: Settings) -> Decimal:
    row = await session.get(AppMetadata, CASH_METADATA_KEY)
    if row is None:
        cash = Decimal(str(settings.paper_initial_eur))
        session.add(AppMetadata(key=CASH_METADATA_KEY, value=str(cash)))
        await session.flush()
        return cash
    return Decimal(row.value)


async def set_cash(session: AsyncSession, cash_eur: Decimal) -> None:
    row = await session.get(AppMetadata, CASH_METADATA_KEY)
    value = str(cash_eur)
    if row is None:
        session.add(AppMetadata(key=CASH_METADATA_KEY, value=value))
    else:
        row.value = value
    await session.flush()


async def get_positions(session: AsyncSession) -> dict[str, PaperPortfolioPosition]:
    result = await session.execute(select(PaperPortfolioPosition))
    return {row.market: row for row in result.scalars()}


async def get_portfolio_state(
    session: AsyncSession,
    settings: Settings,
    *,
    mark_prices: dict[str, Decimal] | None = None,
) -> PortfolioState:
    cash = await get_or_init_cash(session, settings)
    positions = await get_positions(session)
    mark_prices = mark_prices or {}
    total = cash
    for market, position in positions.items():
        mark = mark_prices.get(market, position.avg_price_eur)
        total += position.quantity * mark
    return PortfolioState(cash_eur=cash, positions=positions, total_value_eur=total)


async def apply_paper_trade(
    session: AsyncSession,
    settings: Settings,
    *,
    decision_id: str,
    correlation_id: str,
    market: str,
    side: str,
    quantity: Decimal,
    price: Decimal,
    fee_eur: Decimal,
) -> PaperTrade:
    cash = await get_or_init_cash(session, settings)
    notional = quantity * price

    if side == "buy":
        total_cost = notional + fee_eur
        if cash < total_cost:
            raise ValueError("insufficient_cash")
        cash -= total_cost
        position = await session.get(PaperPortfolioPosition, market)
        if position is None:
            session.add(
                PaperPortfolioPosition(
                    market=market,
                    quantity=quantity,
                    avg_price_eur=price,
                )
            )
        else:
            new_qty = position.quantity + quantity
            position.avg_price_eur = (
                (position.avg_price_eur * position.quantity) + (price * quantity)
            ) / new_qty
            position.quantity = new_qty
    elif side == "sell":
        position = await session.get(PaperPortfolioPosition, market)
        if position is None or position.quantity < quantity:
            raise ValueError("insufficient_position")
        cash += notional - fee_eur
        position.quantity -= quantity
        if position.quantity == 0:
            await session.delete(position)
    else:
        raise ValueError("invalid_side")

    await set_cash(session, cash)

    trade = PaperTrade(
        decision_id=decision_id,
        correlation_id=correlation_id,
        market=market,
        side=side,
        quantity=quantity,
        price=price,
        fee_eur=fee_eur,
    )
    session.add(trade)
    await session.flush()
    await session.refresh(trade)

    state = await get_portfolio_state(session, settings)
    session.add(
        PaperPortfolioSnapshot(
            cash_eur=state.cash_eur,
            total_value_eur=state.total_value_eur,
            positions_json={
                market: {
                    "quantity": str(pos.quantity),
                    "avg_price_eur": str(pos.avg_price_eur),
                }
                for market, pos in state.positions.items()
            },
        )
    )
    await session.flush()
    return trade

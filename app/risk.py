from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.asset_universe import AssetUniverse
from app.circuit_breakers import check_circuit_breakers
from app.config import Settings
from app.liquidity_guard import check_liquidity
from app.models import MarketSnapshot, PaperPortfolioPosition
from app.overtrading_guard import check_overtrading


@dataclass(frozen=True)
class RiskCheckResult:
    approved: bool
    reason: str


async def run_risk_checks(
    session: AsyncSession,
    settings: Settings,
    *,
    universe: AssetUniverse,
    snapshot: MarketSnapshot,
    side: str,
    quantity: Decimal,
    expected_price: Decimal,
) -> RiskCheckResult:
    if side not in {"buy", "sell"}:
        return RiskCheckResult(approved=False, reason="invalid_side")

    if snapshot.market not in universe.markets:
        return RiskCheckResult(approved=False, reason="market_not_in_universe")

    liquidity = check_liquidity(snapshot, settings)
    if not liquidity.ok:
        return RiskCheckResult(approved=False, reason=liquidity.reason)

    overtrading = await check_overtrading(session, settings, market=snapshot.market)
    if not overtrading.ok:
        return RiskCheckResult(approved=False, reason=overtrading.reason)

    breakers = await check_circuit_breakers(session, settings)
    if not breakers.ok:
        return RiskCheckResult(approved=False, reason=breakers.reason)

    notional = quantity * expected_price
    if notional > Decimal(str(settings.max_position_size_eur)):
        return RiskCheckResult(approved=False, reason="max_position_size_exceeded")

    open_positions = await session.scalar(select(func.count(PaperPortfolioPosition.market)))
    if (
        side == "buy"
        and open_positions is not None
        and open_positions >= settings.max_open_positions
    ):
        position = await session.get(PaperPortfolioPosition, snapshot.market)
        if position is None:
            return RiskCheckResult(approved=False, reason="max_open_positions_exceeded")

    if side == "sell":
        position = await session.get(PaperPortfolioPosition, snapshot.market)
        if position is None or position.quantity < quantity:
            return RiskCheckResult(approved=False, reason="insufficient_position")

    return RiskCheckResult(approved=True, reason="approved")

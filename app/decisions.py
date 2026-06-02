import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.asset_universe import AssetUniverse
from app.config import Settings
from app.models import MarketSnapshot, TradingDecision

STRATEGY_NAME = "deterministic_spread_momentum"


@dataclass(frozen=True)
class SignalCandidate:
    market: str
    side: str
    confidence_score: Decimal
    reason: str
    expected_price: Decimal


def generate_signal_candidate(
    snapshots: dict[str, MarketSnapshot],
    universe: AssetUniverse,
    settings: Settings,
    *,
    allowed_markets: set[str] | None = None,
) -> SignalCandidate | None:
    best: SignalCandidate | None = None

    for market in universe.markets:
        if allowed_markets is not None and market not in allowed_markets:
            continue
        snapshot = snapshots.get(market)
        if snapshot is None:
            continue

        bid = Decimal(snapshot.bid)
        ask = Decimal(snapshot.ask)
        last = Decimal(snapshot.last)
        if bid <= 0 or ask <= 0 or last <= 0:
            continue

        mid = (bid + ask) / Decimal("2")
        spread_ratio = (ask - bid) / mid
        confidence = Decimal("1") - (spread_ratio * Decimal("100"))
        if confidence < Decimal("0"):
            confidence = Decimal("0")
        if confidence > Decimal("1"):
            confidence = Decimal("1")

        if confidence < Decimal(str(settings.paper_min_confidence_score)):
            continue

        candidate = SignalCandidate(
            market=market,
            side="buy",
            confidence_score=confidence.quantize(Decimal("0.000001")),
            reason="deterministic_spread_momentum",
            expected_price=ask,
        )
        if best is None or candidate.confidence_score > best.confidence_score:
            best = candidate

    return best


async def create_trading_decision(
    session: AsyncSession,
    *,
    decision_id: str,
    correlation_id: str,
    strategy_name: str,
    reason: str,
    context_json: dict,
    market: str | None = None,
    side: str | None = None,
    confidence_score: Decimal | None = None,
) -> TradingDecision:
    decision = TradingDecision(
        decision_id=decision_id,
        correlation_id=correlation_id,
        market=market,
        strategy_name=strategy_name,
        side=side,
        confidence_score=confidence_score,
        reason=reason,
        context_json=context_json,
    )
    session.add(decision)
    await session.flush()
    await session.refresh(decision)
    return decision


def new_decision_id() -> str:
    return str(uuid.uuid4())

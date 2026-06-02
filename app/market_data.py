from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.asset_universe import AssetUniverse, build_asset_universe
from app.config import Settings
from app.exchanges.bitvavo import BitvavoClient
from app.exchanges.errors import BitvavoApiError, BitvavoResponseError
from app.exchanges.parsing import ticker_quote_to_raw_json
from app.models import MarketSnapshot


class MarketHarvestError(Exception):
    def __init__(
        self,
        reason: str,
        *,
        skipped: tuple["HarvestMarketError", ...] = (),
    ) -> None:
        self.reason = reason
        self.skipped = skipped
        super().__init__(reason)


@dataclass(frozen=True)
class HarvestMarketError:
    market: str
    reason: str


@dataclass(frozen=True)
class HarvestResult:
    stored: int
    markets: tuple[str, ...]
    skipped: tuple[HarvestMarketError, ...]


def compute_spread_bps(bid: Decimal, ask: Decimal) -> Decimal:
    if bid <= 0 or ask <= 0 or ask < bid:
        return Decimal("999999")
    mid = (bid + ask) / Decimal("2")
    return ((ask - bid) / mid) * Decimal("10000")


async def harvest_market_snapshots(
    session: AsyncSession,
    settings: Settings,
    client: BitvavoClient,
    universe: AssetUniverse | None = None,
) -> HarvestResult:
    universe = universe or build_asset_universe(settings)
    fetched_utc = datetime.now(UTC)
    stored = 0
    skipped: list[HarvestMarketError] = []

    for market in universe.markets:
        try:
            quote = await client.get_ticker(market)
            bid = Decimal(quote.bid)
            ask = Decimal(quote.ask)
            last = Decimal(quote.last)
            spread_bps = compute_spread_bps(bid, ask)
            if quote.volume_quote:
                volume = Decimal(quote.volume_quote)
            elif quote.volume and last > 0:
                volume = Decimal(quote.volume) * last
            else:
                volume = Decimal(quote.volume) if quote.volume else None

            snapshot = MarketSnapshot(
                market=market,
                bid=bid,
                ask=ask,
                last=last,
                spread_bps=spread_bps,
                volume_24h=volume,
                source="bitvavo",
                fetched_utc=fetched_utc,
                raw_json={
                    **ticker_quote_to_raw_json(quote),
                    "volume_stored_as_quote": "true",
                },
            )
            session.add(snapshot)
            stored += 1
        except (BitvavoApiError, BitvavoResponseError) as exc:
            skipped.append(HarvestMarketError(market=market, reason=str(exc)))

    if stored == 0:
        reason = "exchange_unavailable" if skipped else "no_markets_configured"
        raise MarketHarvestError(reason, skipped=tuple(skipped))

    await session.flush()
    return HarvestResult(
        stored=stored,
        markets=universe.markets,
        skipped=tuple(skipped),
    )


async def count_market_snapshots(session: AsyncSession) -> int:
    result = await session.scalar(select(func.count(MarketSnapshot.id)))
    return int(result or 0)


async def get_latest_snapshots(session: AsyncSession) -> dict[str, MarketSnapshot]:
    result = await session.execute(
        select(MarketSnapshot).order_by(MarketSnapshot.market, MarketSnapshot.created_utc.desc())
    )
    latest: dict[str, MarketSnapshot] = {}
    for snapshot in result.scalars():
        if snapshot.market not in latest:
            latest[snapshot.market] = snapshot
    return latest

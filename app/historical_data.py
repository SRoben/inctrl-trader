from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.exchanges.bitvavo import BitvavoClient
from app.models import HistoricalCandle

SUPPORTED_TIMEFRAMES = frozenset({"5m", "15m", "1h", "4h", "1d"})
BITVAVO_INTERVALS = {
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
}


@dataclass(frozen=True)
class CandleImportResult:
    inserted: int
    skipped: int
    market: str
    timeframe: str


def validate_timeframe(timeframe: str) -> str:
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    return timeframe


def parse_bitvavo_candle(row: list, *, market: str, timeframe: str) -> dict:
    if len(row) < 6:
        raise ValueError(f"invalid candle row for {market} {timeframe}")
    ts_ms = int(row[0])
    return {
        "exchange": "bitvavo",
        "market": market,
        "timeframe": timeframe,
        "open": Decimal(str(row[1])),
        "high": Decimal(str(row[2])),
        "low": Decimal(str(row[3])),
        "close": Decimal(str(row[4])),
        "volume": Decimal(str(row[5])),
        "candle_start_utc": datetime.fromtimestamp(ts_ms / 1000, tz=UTC),
        "collected_utc": datetime.now(UTC),
    }


async def import_historical_candles(
    session: AsyncSession,
    settings: Settings,
    client: BitvavoClient,
    *,
    market: str,
    timeframe: str,
    limit: int | None = None,
) -> CandleImportResult:
    timeframe = validate_timeframe(timeframe)
    limit = limit or settings.historical_candle_limit
    interval = BITVAVO_INTERVALS[timeframe]
    rows = await client.get_candles(market, interval=interval, limit=limit)

    inserted = 0
    skipped = 0
    for row in rows:
        candle = parse_bitvavo_candle(row, market=market, timeframe=timeframe)
        stmt = (
            insert(HistoricalCandle)
            .values(**candle)
            .on_conflict_do_nothing(constraint="uq_historical_candles_key")
        )
        result = await session.execute(stmt)
        if result.rowcount:
            inserted += 1
        else:
            skipped += 1

    await session.flush()
    return CandleImportResult(
        inserted=inserted,
        skipped=skipped,
        market=market,
        timeframe=timeframe,
    )


async def fetch_stored_candles(
    session: AsyncSession,
    *,
    market: str,
    timeframe: str,
    exchange: str = "bitvavo",
) -> list[HistoricalCandle]:
    timeframe = validate_timeframe(timeframe)
    result = await session.execute(
        select(HistoricalCandle)
        .where(
            HistoricalCandle.exchange == exchange,
            HistoricalCandle.market == market,
            HistoricalCandle.timeframe == timeframe,
        )
        .order_by(HistoricalCandle.candle_start_utc.asc())
    )
    return list(result.scalars())

"""Persist and query historical events and measured impacts."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.taxonomy import is_valid_event_type, normalize_event_type
from app.models import HistoricalEvent, HistoricalEventImpact


@dataclass(frozen=True)
class EventImportItem:
    event_type: str
    headline: str
    source: str
    region: str
    event_timestamp: datetime
    metadata_json: dict
    impacts: tuple[dict, ...]


@dataclass(frozen=True)
class StoredEvent:
    id: UUID
    event_type: str
    headline: str
    source: str
    region: str
    event_timestamp: datetime
    metadata_json: dict

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "event_type": self.event_type,
            "headline": self.headline,
            "source": self.source,
            "region": self.region,
            "event_timestamp": self.event_timestamp.isoformat(),
            "metadata_json": self.metadata_json,
        }


class HistoricalEventStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def import_events(self, items: list[EventImportItem]) -> dict:
        stored = 0
        impacts_stored = 0
        skipped: list[dict] = []

        for item in items:
            event_type = normalize_event_type(item.event_type)
            if not is_valid_event_type(event_type):
                skipped.append({"headline": item.headline, "reason": "invalid_event_type"})
                continue

            row = HistoricalEvent(
                event_type=event_type,
                headline=item.headline,
                source=item.source,
                region=item.region.strip().lower() or "global",
                event_timestamp=item.event_timestamp,
                metadata_json=item.metadata_json,
            )
            self._session.add(row)
            await self._session.flush()
            stored += 1

            for impact in item.impacts:
                asset = str(impact.get("asset", "")).strip()
                if not asset:
                    continue
                self._session.add(
                    HistoricalEventImpact(
                        event_id=row.id,
                        asset=asset,
                        return_1d=_to_decimal(impact.get("return_1d")),
                        return_7d=_to_decimal(impact.get("return_7d")),
                        return_30d=_to_decimal(impact.get("return_30d")),
                        volatility_change=_to_decimal(impact.get("volatility_change")),
                        drawdown=_to_decimal(impact.get("drawdown")),
                    )
                )
                impacts_stored += 1

        await self._session.flush()
        return {
            "stored_events": stored,
            "stored_impacts": impacts_stored,
            "skipped": skipped,
        }

    async def list_events(
        self,
        *,
        event_type: str | None = None,
        region: str | None = None,
        limit: int = 50,
    ) -> list[StoredEvent]:
        query = select(HistoricalEvent).order_by(HistoricalEvent.event_timestamp.desc())
        if event_type:
            query = query.where(
                HistoricalEvent.event_type == normalize_event_type(event_type)
            )
        if region:
            query = query.where(HistoricalEvent.region == region.strip().lower())
        query = query.limit(min(max(limit, 1), 500))
        rows = await self._session.execute(query)
        return [_to_stored(row) for row in rows.scalars()]

    async def get_event(self, event_id: UUID) -> StoredEvent | None:
        row = await self._session.get(HistoricalEvent, event_id)
        return _to_stored(row) if row else None

    async def list_impacts_for_type(
        self,
        event_type: str,
        *,
        asset: str | None = None,
    ) -> list[tuple[StoredEvent, HistoricalEventImpact]]:
        event_type = normalize_event_type(event_type)
        query = (
            select(HistoricalEvent, HistoricalEventImpact)
            .join(
                HistoricalEventImpact,
                HistoricalEventImpact.event_id == HistoricalEvent.id,
            )
            .where(HistoricalEvent.event_type == event_type)
        )
        if asset:
            query = query.where(HistoricalEventImpact.asset == asset)
        rows = await self._session.execute(query)
        return [( _to_stored(event), impact) for event, impact in rows.all()]

    async def latest_event_of_type(self, event_type: str) -> StoredEvent | None:
        rows = await self.list_events(event_type=event_type, limit=1)
        return rows[0] if rows else None

    async def find_by_seed_id(self, seed_id: str) -> StoredEvent | None:
        rows = await self._session.execute(
            select(HistoricalEvent).where(
                HistoricalEvent.metadata_json.contains({"seed_id": seed_id})
            ).limit(1)
        )
        row = rows.scalar_one_or_none()
        return _to_stored(row) if row else None

    async def list_bootstrap_seed_ids(self) -> set[str]:
        result = await self._session.execute(
            select(HistoricalEvent.metadata_json).where(
                HistoricalEvent.metadata_json.contains({"bootstrap": True})
            )
        )
        seed_ids: set[str] = set()
        for metadata in result.scalars():
            seed_id = metadata.get("seed_id")
            if seed_id:
                seed_ids.add(str(seed_id))
        return seed_ids

    async def count_events(self) -> int:
        return int(
            await self._session.scalar(select(func.count()).select_from(HistoricalEvent)) or 0
        )

    async def has_impact(self, event_id: UUID, asset: str) -> bool:
        count = await self._session.scalar(
            select(func.count())
            .select_from(HistoricalEventImpact)
            .where(
                HistoricalEventImpact.event_id == event_id,
                HistoricalEventImpact.asset == asset,
            )
        )
        return int(count or 0) > 0

    async def insert_impact(self, event_id: UUID, impact: dict) -> None:
        asset = str(impact.get("asset", "")).strip()
        if not asset:
            raise ValueError("impact payload requires asset")
        self._session.add(
            HistoricalEventImpact(
                event_id=event_id,
                asset=asset,
                return_1d=_to_decimal(impact.get("return_1d")),
                return_7d=_to_decimal(impact.get("return_7d")),
                return_30d=_to_decimal(impact.get("return_30d")),
                volatility_change=_to_decimal(impact.get("volatility_change")),
                drawdown=_to_decimal(impact.get("drawdown")),
            )
        )
        await self._session.flush()

    async def count_impacts_for_event(self, event_id: UUID) -> int:
        count = await self._session.scalar(
            select(func.count())
            .select_from(HistoricalEventImpact)
            .where(HistoricalEventImpact.event_id == event_id)
        )
        return int(count or 0)


def _to_stored(row: HistoricalEvent) -> StoredEvent:
    return StoredEvent(
        id=row.id,
        event_type=row.event_type,
        headline=row.headline,
        source=row.source,
        region=row.region,
        event_timestamp=row.event_timestamp,
        metadata_json=row.metadata_json,
    )


def _to_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def parse_timestamp(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        ts = value
    else:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts

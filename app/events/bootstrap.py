"""Bootstrap historical events from auditable seed data and stored candles."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.events.impact_calculator import ImpactCalculationResult, calculate_impact_from_candles
from app.events.store import EventImportItem, HistoricalEventStore, parse_timestamp
from app.events.taxonomy import normalize_event_type
from app.historical_data import fetch_stored_candles
from app.models import HistoricalEvent, HistoricalEventImpact

DEFAULT_SEED_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "historical_events_seed.json"
)
BOOTSTRAP_SOURCE = "inctrl_bootstrap_v1"


@dataclass(frozen=True)
class _AssetImpactOutcome:
    asset: str
    status: str
    impact_payload: dict | None = None


@dataclass(frozen=True)
class BootstrapStatus:
    seed_version: int
    seed_event_count: int
    bootstrapped_event_count: int
    total_impact_rows: int
    impacts_from_bootstrap: int
    last_bootstrap_utc: str | None
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_version": self.seed_version,
            "seed_event_count": self.seed_event_count,
            "bootstrapped_event_count": self.bootstrapped_event_count,
            "total_impact_rows": self.total_impact_rows,
            "impacts_from_bootstrap": self.impacts_from_bootstrap,
            "last_bootstrap_utc": self.last_bootstrap_utc,
            "explanation": self.explanation,
        }


class HistoricalEventBootstrapService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        seed_path: Path | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._store = HistoricalEventStore(session)
        self._seed_path = seed_path or DEFAULT_SEED_PATH

    def load_seed_file(self) -> dict[str, Any]:
        if not self._seed_path.is_file():
            raise FileNotFoundError(f"Seed file not found: {self._seed_path}")
        import json

        with self._seed_path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        if "events" not in payload or not isinstance(payload["events"], list):
            raise ValueError("Seed file must contain an 'events' array")
        return payload

    async def get_status(self) -> BootstrapStatus:
        seed = self.load_seed_file()
        seed_ids = {
            str(entry["seed_id"])
            for entry in seed["events"]
            if entry.get("seed_id")
        }
        existing_ids = await self._store.list_bootstrap_seed_ids()
        bootstrapped = len(seed_ids & existing_ids)

        impact_count = await self._session.scalar(
            select(func.count(HistoricalEventImpact.id))
        ) or 0
        bootstrap_impacts = await self._session.scalar(
            select(func.count(HistoricalEventImpact.id))
            .select_from(HistoricalEventImpact)
            .join(HistoricalEvent, HistoricalEvent.id == HistoricalEventImpact.event_id)
            .where(HistoricalEvent.metadata_json.contains({"bootstrap": True}))
        ) or 0
        last_run = await self._session.scalar(
            select(func.max(HistoricalEvent.created_utc)).where(
                HistoricalEvent.metadata_json.contains({"bootstrap": True})
            )
        )

        return BootstrapStatus(
            seed_version=int(seed.get("version", 1)),
            seed_event_count=len(seed["events"]),
            bootstrapped_event_count=bootstrapped,
            total_impact_rows=int(impact_count),
            impacts_from_bootstrap=int(bootstrap_impacts),
            last_bootstrap_utc=last_run.isoformat() if last_run else None,
            explanation=(
                f"{bootstrapped}/{len(seed['events'])} seed events present; "
                f"{bootstrap_impacts} impact row(s) from bootstrap. "
                "Import 1d candles for affected assets before bootstrap for impacts."
            ),
        )

    async def run_bootstrap(self, *, dry_run: bool = False) -> dict[str, Any]:
        seed = self.load_seed_file()
        items: list[EventImportItem] = []
        details: list[dict[str, Any]] = []
        events_inserted = 0
        events_skipped_existing = 0
        impacts_calculated = 0
        impacts_skipped_existing = 0
        impacts_skipped_missing_candles = 0
        stored_impacts = 0

        for entry in seed["events"]:
            seed_id = str(entry["seed_id"])
            existing = await self._store.find_by_seed_id(seed_id)
            affected_assets = list(entry.get("affected_assets", []))
            event_ts = (
                existing.event_timestamp
                if existing is not None
                else parse_timestamp(entry["event_timestamp"])
            )

            if existing is not None:
                events_skipped_existing += 1
                asset_outcomes = await self._resolve_impacts_for_event(
                    existing.id,
                    affected_assets,
                    event_ts,
                    dry_run=dry_run,
                )
            else:
                asset_outcomes = await self._compute_impacts_for_assets(
                    affected_assets,
                    event_ts,
                )
                impact_status = {o.asset: o.status for o in asset_outcomes}
                impacts = tuple(
                    o.impact_payload
                    for o in asset_outcomes
                    if o.impact_payload is not None
                )
                seed_confidence = Decimal(str(entry.get("confidence", 0.5)))
                metadata = {
                    "seed_id": seed_id,
                    "bootstrap": True,
                    "seed_confidence": str(seed_confidence.quantize(Decimal("0.0001"))),
                    "notes": entry.get("notes", ""),
                    "narrative_tags": entry.get("narrative_tags", []),
                    "impact_status": impact_status,
                    "bootstrap_source": BOOTSTRAP_SOURCE,
                    "bootstrap_run_utc": datetime.now(UTC).isoformat(),
                }
                items.append(
                    EventImportItem(
                        event_type=normalize_event_type(entry["event_type"]),
                        headline=str(entry["headline"]),
                        source=str(entry.get("source", BOOTSTRAP_SOURCE)),
                        region=str(entry.get("region", "global")),
                        event_timestamp=event_ts,
                        metadata_json=metadata,
                        impacts=impacts,
                    )
                )

            event_counts = _summarize_outcomes(asset_outcomes)
            impacts_calculated += event_counts["calculated"]
            impacts_skipped_existing += event_counts["skipped_existing"]
            impacts_skipped_missing_candles += event_counts["missing_candles"]
            if existing is not None and not dry_run:
                stored_impacts += event_counts["calculated"]

            details.append(
                _detail_for_entry(
                    entry,
                    seed_id=seed_id,
                    existing=existing is not None,
                    dry_run=dry_run,
                    asset_outcomes=asset_outcomes,
                )
            )

        if not dry_run and items:
            result = await self._store.import_events(items)
            events_inserted = result["stored_events"]
            stored_impacts += result["stored_impacts"]

        return {
            "status": "dry_run" if dry_run else "ok",
            "seed_version": seed.get("version", 1),
            "events_inserted": events_inserted,
            "events_skipped_existing": events_skipped_existing,
            "impacts_calculated": impacts_calculated,
            "impacts_skipped_existing": impacts_skipped_existing,
            "impacts_skipped_missing_candles": impacts_skipped_missing_candles,
            "stored_impacts": stored_impacts,
            "details": details,
            "explanation": (
                "Bootstrap stores seed events once (by seed_id) and computes impacts "
                "from stored OHLCV only. Re-runs backfill missing impacts without "
                "duplicating events or existing impact rows."
            ),
        }

    async def _resolve_impacts_for_event(
        self,
        event_id: UUID,
        affected_assets: list[str],
        event_timestamp: datetime,
        *,
        dry_run: bool,
    ) -> list[_AssetImpactOutcome]:
        outcomes: list[_AssetImpactOutcome] = []
        for asset in affected_assets:
            if await self._store.has_impact(event_id, asset):
                outcomes.append(_AssetImpactOutcome(asset=asset, status="skipped_existing"))
                continue

            calc = await self._calculate_impact(asset, event_timestamp)
            payload = calc.to_impact_dict()
            if payload is None:
                outcomes.append(_AssetImpactOutcome(asset=asset, status="missing_candles"))
                continue

            if not dry_run:
                await self._store.insert_impact(event_id, payload)
            outcomes.append(
                _AssetImpactOutcome(
                    asset=asset,
                    status="calculated",
                    impact_payload=payload,
                )
            )
        return outcomes

    async def _compute_impacts_for_assets(
        self,
        affected_assets: list[str],
        event_timestamp: datetime,
    ) -> list[_AssetImpactOutcome]:
        outcomes: list[_AssetImpactOutcome] = []
        for asset in affected_assets:
            calc = await self._calculate_impact(asset, event_timestamp)
            payload = calc.to_impact_dict()
            if payload is None:
                outcomes.append(_AssetImpactOutcome(asset=asset, status="missing_candles"))
            else:
                outcomes.append(
                    _AssetImpactOutcome(
                        asset=asset,
                        status="calculated",
                        impact_payload=payload,
                    )
                )
        return outcomes

    async def _calculate_impact(
        self,
        asset: str,
        event_timestamp: datetime,
    ) -> ImpactCalculationResult:
        candles = await fetch_stored_candles(
            self._session,
            market=asset,
            timeframe="1d",
            exchange="bitvavo",
        )
        if not candles:
            candles = await fetch_stored_candles(
                self._session,
                market=asset,
                timeframe=self._settings.alpha_timeframe,
                exchange="bitvavo",
            )
        return calculate_impact_from_candles(
            candles,
            asset=asset,
            event_timestamp=event_timestamp,
        )


def _summarize_outcomes(outcomes: list[_AssetImpactOutcome]) -> dict[str, int]:
    return {
        "calculated": sum(1 for item in outcomes if item.status == "calculated"),
        "skipped_existing": sum(1 for item in outcomes if item.status == "skipped_existing"),
        "missing_candles": sum(1 for item in outcomes if item.status == "missing_candles"),
    }


def _detail_for_entry(
    entry: dict[str, Any],
    *,
    seed_id: str,
    existing: bool,
    dry_run: bool,
    asset_outcomes: list[_AssetImpactOutcome],
) -> dict[str, Any]:
    impact_status = {item.asset: item.status for item in asset_outcomes}
    if existing:
        status = "skipped_existing"
    elif dry_run:
        status = "pending_insert"
    else:
        status = "inserted"
    return {
        "seed_id": seed_id,
        "status": status,
        "headline": entry.get("headline"),
        "event_type": normalize_event_type(entry["event_type"]),
        "impacts_calculated": sum(1 for s in impact_status.values() if s == "calculated"),
        "impacts_skipped_existing": sum(
            1 for s in impact_status.values() if s == "skipped_existing"
        ),
        "impacts_skipped_missing_candles": sum(
            1 for s in impact_status.values() if s == "missing_candles"
        ),
        "impact_status": impact_status,
    }

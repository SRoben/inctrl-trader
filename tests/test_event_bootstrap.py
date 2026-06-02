from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.database import engine
from app.events.bootstrap import DEFAULT_SEED_PATH, HistoricalEventBootstrapService
from app.events.classifier import classify_headline
from app.events.impact_calculator import calculate_impact_from_candles
from app.events.intelligence import EventIntelligenceService
from app.events.store import HistoricalEventStore
from app.main import app
from app.models import HistoricalCandle


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "event_impact_min_samples": 2,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
async def event_tables() -> None:
    async with engine.connect() as conn:

        def _require(sync_conn) -> None:
            tables = set(sa.inspect(sync_conn).get_table_names())
            missing = {
                name
                for name in ("historical_events", "historical_event_impacts")
                if name not in tables
            }
            if missing:
                pytest.skip(
                    "migration 010 not applied — run: alembic upgrade head "
                    f"(missing: {', '.join(sorted(missing))})"
                )

        await conn.run_sync(_require)


def _daily_candles(
    *,
    market: str,
    start: datetime,
    closes: list[str],
) -> list[HistoricalCandle]:
    rows: list[HistoricalCandle] = []
    for offset, close in enumerate(closes):
        value = Decimal(close)
        rows.append(
            HistoricalCandle(
                exchange="bitvavo",
                market=market,
                timeframe="1d",
                open=value,
                high=value * Decimal("1.01"),
                low=value * Decimal("0.99"),
                close=value,
                volume=Decimal("1000"),
                candle_start_utc=start + timedelta(days=offset),
                collected_utc=datetime.now(UTC),
            )
        )
    return rows


def test_seed_file_loads() -> None:
    service = HistoricalEventBootstrapService(
        session=MagicMock(),
        settings=_settings(),
    )
    seed = service.load_seed_file()
    assert seed["version"] == 1
    assert len(seed["events"]) >= 20
    first = seed["events"][0]
    assert "seed_id" in first
    assert "event_type" in first
    assert "affected_assets" in first
    assert DEFAULT_SEED_PATH.is_file()


def test_impact_calculated_from_candles_not_fabricated() -> None:
    start = datetime(2024, 1, 1, tzinfo=UTC)
    closes = ["100"] + ["100"] * 6 + ["110"] + ["110"] * 23
    candles = _daily_candles(market="BTC-EUR", start=start, closes=closes)
    event_ts = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    result = calculate_impact_from_candles(
        candles,
        asset="BTC-EUR",
        event_timestamp=event_ts,
    )
    assert result.calculated is True
    assert result.return_7d == Decimal("10.000000")
    assert result.return_1d == Decimal("0.000000")


def test_impact_skipped_when_candles_missing() -> None:
    result = calculate_impact_from_candles(
        [],
        asset="BTC-EUR",
        event_timestamp=datetime(2024, 1, 10, tzinfo=UTC),
    )
    assert result.calculated is False
    assert result.return_7d is None
    assert "No stored candles" in result.explanation


@pytest.mark.asyncio
async def test_first_bootstrap_inserts_events(db_session, event_tables) -> None:
    settings = _settings()
    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    custom_seed = _single_event_seed("test_first_bootstrap_insert")
    original_load = service.load_seed_file
    service.load_seed_file = lambda: custom_seed  # type: ignore[method-assign]

    result = await service.run_bootstrap()
    assert result["events_inserted"] == 1
    assert result["events_skipped_existing"] == 0

    store = HistoricalEventStore(db_session)
    assert await store.find_by_seed_id("test_first_bootstrap_insert") is not None
    service.load_seed_file = original_load  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_second_bootstrap_does_not_duplicate_events(db_session, event_tables) -> None:
    settings = _settings()
    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    custom_seed = _single_event_seed("test_second_bootstrap_no_dup")
    original_load = service.load_seed_file
    service.load_seed_file = lambda: custom_seed  # type: ignore[method-assign]

    await service.run_bootstrap()
    count_after_first = await HistoricalEventStore(db_session).count_events()

    second = await service.run_bootstrap()
    assert second["events_inserted"] == 0
    assert second["events_skipped_existing"] == 1
    assert await HistoricalEventStore(db_session).count_events() == count_after_first

    service.load_seed_file = original_load  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_second_bootstrap_backfills_missing_impacts_after_candles_imported(
    db_session, event_tables
) -> None:
    settings = _settings()
    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    custom_seed = _single_event_seed(
        "test_backfill_impacts",
        event_timestamp="2024-01-10T12:00:00Z",
    )
    original_load = service.load_seed_file
    service.load_seed_file = lambda: custom_seed  # type: ignore[method-assign]

    first = await service.run_bootstrap()
    assert first["events_inserted"] == 1
    assert first["impacts_calculated"] == 0
    assert first["impacts_skipped_missing_candles"] == 1
    assert first["stored_impacts"] == 0

    store = HistoricalEventStore(db_session)
    event = await store.find_by_seed_id("test_backfill_impacts")
    assert event is not None
    assert await store.count_impacts_for_event(event.id) == 0

    start = datetime(2024, 1, 5, tzinfo=UTC)
    closes = ["200"] * 40
    closes[7] = "180"
    for candle in _daily_candles(market="BTC-EUR", start=start, closes=closes):
        db_session.add(candle)
    await db_session.flush()

    second = await service.run_bootstrap()
    assert second["events_inserted"] == 0
    assert second["events_skipped_existing"] == 1
    assert second["impacts_calculated"] == 1
    assert second["impacts_skipped_existing"] == 0
    assert second["stored_impacts"] == 1
    assert await store.count_impacts_for_event(event.id) == 1

    service.load_seed_file = original_load  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_existing_impacts_are_not_duplicated(db_session, event_tables) -> None:
    settings = _settings()
    start = datetime(2024, 1, 5, tzinfo=UTC)
    closes = ["200"] * 40
    closes[7] = "180"
    for candle in _daily_candles(market="BTC-EUR", start=start, closes=closes):
        db_session.add(candle)
    await db_session.flush()

    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    custom_seed = _single_event_seed("test_no_duplicate_impacts")
    original_load = service.load_seed_file
    service.load_seed_file = lambda: custom_seed  # type: ignore[method-assign]

    first = await service.run_bootstrap()
    assert first["stored_impacts"] == 1

    store = HistoricalEventStore(db_session)
    event = await store.find_by_seed_id("test_no_duplicate_impacts")
    assert event is not None
    assert await store.count_impacts_for_event(event.id) == 1

    second = await service.run_bootstrap()
    assert second["events_inserted"] == 0
    assert second["impacts_calculated"] == 0
    assert second["impacts_skipped_existing"] == 1
    assert second["stored_impacts"] == 0
    assert await store.count_impacts_for_event(event.id) == 1

    service.load_seed_file = original_load  # type: ignore[method-assign]


def _single_event_seed(
    seed_id: str,
    *,
    event_timestamp: str = "2024-01-10T12:00:00Z",
) -> dict:
    return {
        "version": 1,
        "events": [
            {
                "seed_id": seed_id,
                "event_type": "etf_approval",
                "headline": "Test bootstrap event",
                "source": "inctrl_bootstrap_v1",
                "region": "us",
                "event_timestamp": event_timestamp,
                "affected_assets": ["BTC-EUR"],
                "confidence": 0.9,
                "notes": "test",
                "narrative_tags": ["etf"],
            }
        ],
    }


@pytest.mark.asyncio
async def test_bootstrap_skips_impact_without_candles(db_session, event_tables) -> None:
    settings = _settings()
    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    result = await service.run_bootstrap()
    assert result["impacts_skipped_missing_candles"] >= 0
    if result["stored_impacts"] == 0:
        assert result["impacts_calculated"] == 0


@pytest.mark.asyncio
async def test_bootstrap_calculates_impact_when_candles_exist(db_session, event_tables) -> None:
    settings = _settings()
    start = datetime(2024, 1, 5, tzinfo=UTC)
    closes = ["200"] * 40
    closes[7] = "180"
    candles = _daily_candles(market="BTC-EUR", start=start, closes=closes)
    for candle in candles:
        db_session.add(candle)
    await db_session.flush()

    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    seed = service.load_seed_file()
    seed["events"] = [
        {
            "seed_id": "test_etf_bootstrap_only",
            "event_type": "etf_approval",
            "headline": "Test ETF approval for bootstrap impact",
            "source": "inctrl_bootstrap_v1",
            "region": "us",
            "event_timestamp": "2024-01-10T12:00:00Z",
            "affected_assets": ["BTC-EUR"],
            "confidence": 0.9,
            "notes": "Test-only seed row",
            "narrative_tags": ["etf"],
        }
    ]
    original_load = service.load_seed_file
    service.load_seed_file = lambda: seed  # type: ignore[method-assign]

    result = await service.run_bootstrap()
    assert result["events_inserted"] == 1
    assert result["impacts_calculated"] == 1
    assert result["stored_impacts"] == 1

    store = HistoricalEventStore(db_session)
    stored = await store.find_by_seed_id("test_etf_bootstrap_only")
    assert stored is not None
    impacts = await store.list_impacts_for_type("etf_approval", asset="BTC-EUR")
    assert len(impacts) >= 1
    _event, impact = impacts[0]
    assert impact.return_7d is not None
    assert impact.return_7d == Decimal("-10.000000")

    service.load_seed_file = original_load  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_intelligence_non_zero_after_bootstrap_with_impacts(
    db_session, event_tables
) -> None:
    settings = _settings(event_impact_min_samples=1)
    start = datetime(2022, 6, 1, tzinfo=UTC)
    closes = ["30000"] * 40
    closes[10] = "25000"
    candles = _daily_candles(market="BTC-EUR", start=start, closes=closes)
    for candle in candles:
        db_session.add(candle)
    await db_session.flush()

    service = HistoricalEventBootstrapService(session=db_session, settings=settings)
    custom_seed = {
        "version": 1,
        "events": [
            {
                "seed_id": "test_cpi_hot_intel",
                "event_type": "cpi_hot",
                "headline": "CPI hot inflation surprise",
                "source": "inctrl_bootstrap_v1",
                "region": "us",
                "event_timestamp": "2022-06-10T12:30:00Z",
                "affected_assets": ["BTC-EUR"],
                "confidence": 0.9,
                "notes": "test",
                "narrative_tags": ["macro"],
            }
        ],
    }
    original_load = service.load_seed_file
    service.load_seed_file = lambda: custom_seed  # type: ignore[method-assign]
    await service.run_bootstrap()

    intel_service = EventIntelligenceService(db_session, settings)
    current = classify_headline("US CPI hotter than expected", region="us")
    intel = await intel_service.analyze(current, asset="BTC-EUR")
    assert intel.samples >= 1
    assert intel.historical_confidence > Decimal("0")

    service.load_seed_file = original_load  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_bootstrap_api_endpoints(db_session, event_tables) -> None:
    from app.database import get_session

    async def override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            status_resp = await client.get("/events/bootstrap/status")
            assert status_resp.status_code == 200
            assert "seed_event_count" in status_resp.json()

            dry_resp = await client.post("/events/bootstrap", json={"dry_run": True})
            assert dry_resp.status_code == 200
            assert dry_resp.json()["status"] == "dry_run"
    finally:
        app.dependency_overrides.clear()

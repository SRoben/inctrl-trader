from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.database import engine
from app.decision_analytics import DecisionAnalyticsService
from app.events.classifier import classify_headline
from app.events.impact import EventImpactEngine
from app.events.intelligence import EventIntelligenceService, apply_historical_adjustments
from app.events.similarity import EventSimilarityEngine, _score_similarity
from app.events.store import EventImportItem, HistoricalEventStore
from app.events.taxonomy import EVENT_TYPES, is_valid_event_type, normalize_event_type
from app.main import app
from app.opportunity_ranking import OpportunityRankingEngine
from app.risk_intelligence import RiskIntelligenceReport, RiskIntelligenceService, TradingGate
from app.trade_frequency_controller import RankedOpportunity


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "alpha_min_conviction_score": 65.0,
        "event_impact_min_samples": 2,
        "event_catalyst_adjustment_max": 8.0,
        "event_narrative_adjustment_max": 6.0,
        "event_evidence_adjustment_max": 10.0,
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


def test_event_taxonomy_validation() -> None:
    assert len(EVENT_TYPES) == 26
    assert is_valid_event_type("fed_rate_hike")
    assert not is_valid_event_type("moon_landing")
    assert normalize_event_type("Fed-Rate-Hike") == "fed_rate_hike"
    assert normalize_event_type("meme") == "meme_narrative"
    assert normalize_event_type(None) == "unknown"


def test_similarity_matching_exact_type_and_region() -> None:
    current = classify_headline("Fed announces rate hike amid inflation", region="us")
    historical = MagicMock()
    historical.event_type = "fed_rate_hike"
    historical.region = "us"
    historical.headline = "Federal Reserve raises rates"
    historical.metadata_json = {"narrative_tags": ["macro"]}
    score, reasons = _score_similarity(current, historical)
    assert score >= Decimal("0.75")
    assert "exact_type_match" in reasons
    assert "region_match" in reasons


@pytest.mark.asyncio
async def test_impact_calculation_and_confidence(db_session, event_tables) -> None:
    settings = _settings(event_impact_min_samples=2)
    store = HistoricalEventStore(db_session)
    ts = datetime(2024, 1, 15, tzinfo=UTC)
    await store.import_events(
        [
            EventImportItem(
                event_type="tariff_escalation",
                headline="Tariff hike on imports",
                source="research",
                region="us",
                event_timestamp=ts,
                metadata_json={"narrative_tags": ["risk_off"]},
                impacts=(
                    {"asset": "BTC-EUR", "return_7d": -4.0, "drawdown": -6.0},
                    {"asset": "BTC-EUR", "return_7d": -3.5, "drawdown": -5.0},
                ),
            ),
            EventImportItem(
                event_type="tariff_escalation",
                headline="Trade war escalation",
                source="research",
                region="us",
                event_timestamp=ts,
                metadata_json={},
                impacts=({"asset": "BTC-EUR", "return_7d": -5.0},),
            ),
        ]
    )
    engine_impact = EventImpactEngine(db_session, settings)
    stats = await engine_impact.calculate("tariff_escalation", asset="BTC-EUR")
    assert stats.samples == 3
    assert stats.avg_return_7d == Decimal("-4.166667")
    assert stats.win_rate == Decimal("0")
    assert stats.confidence == Decimal("1")


@pytest.mark.asyncio
async def test_event_intelligence_bearish_output(db_session, event_tables) -> None:
    settings = _settings()
    store = HistoricalEventStore(db_session)
    await store.import_events(
        [
            EventImportItem(
                event_type="tariff_escalation",
                headline="Tariff escalation",
                source="test",
                region="global",
                event_timestamp=datetime(2024, 6, 1, tzinfo=UTC),
                metadata_json={},
                impacts=({"asset": "BTC-EUR", "return_7d": -4.1},) * 5,
            )
        ]
    )
    current = classify_headline("New tariff hike on goods", region="global")
    service = EventIntelligenceService(db_session, settings)
    intel = await service.analyze(current, asset="BTC-EUR")
    assert intel.event_type == "tariff_escalation"
    assert intel.expected_direction == "bearish"
    assert intel.samples >= 5
    assert intel.historical_confidence > Decimal("0")


def test_bullish_historical_evidence_increases_conviction_components() -> None:
    settings = _settings()
    intel = MagicMock()
    intel.samples = 10
    intel.expected_direction = "bullish"
    intel.event_support_score = Decimal("0.8")
    intel.event_type = "etf_approval"
    catalyst, narrative, evidence, note = apply_historical_adjustments(
        settings,
        catalyst_score=Decimal("50"),
        narrative_strength=Decimal("50"),
        historical_evidence=Decimal("50"),
        intelligence=intel,
    )
    assert catalyst > Decimal("50")
    assert narrative > Decimal("50")
    assert evidence > Decimal("50")
    assert note is not None


def test_bearish_historical_evidence_decreases_conviction_components() -> None:
    settings = _settings()
    intel = MagicMock()
    intel.samples = 10
    intel.expected_direction = "bearish"
    intel.event_support_score = Decimal("0.75")
    intel.event_type = "tariff_escalation"
    catalyst, narrative, evidence, _note = apply_historical_adjustments(
        settings,
        catalyst_score=Decimal("60"),
        narrative_strength=Decimal("60"),
        historical_evidence=Decimal("60"),
        intelligence=intel,
    )
    assert catalyst < Decimal("60")
    assert narrative < Decimal("60")
    assert evidence < Decimal("60")


def test_risk_controls_still_win_despite_bullish_event_intel() -> None:
    settings = _settings()
    intel = MagicMock()
    intel.samples = 20
    intel.expected_direction = "bullish"
    intel.event_support_score = Decimal("1")
    intel.event_type = "etf_approval"
    catalyst, _, _, _ = apply_historical_adjustments(
        settings,
        catalyst_score=Decimal("95"),
        narrative_strength=Decimal("95"),
        historical_evidence=Decimal("95"),
        intelligence=intel,
    )
    assert catalyst <= Decimal("100")


def test_kill_switch_still_wins_over_high_conviction() -> None:
    settings = _settings()
    service = RiskIntelligenceService(session=MagicMock(), settings=settings)
    report = RiskIntelligenceReport(
        regime=MagicMock(opportunity_multiplier=Decimal("1"), insufficient_data=False),
        macro=MagicMock(opportunity_multiplier=Decimal("1")),
        calendar=MagicMock(),
        correlation=MagicMock(),
        drawdown=MagicMock(block_new_entries=False),
        risk_profile=MagicMock(
            position_scale=Decimal("1"),
            conviction_adjustment=Decimal("0"),
            risk_tier="balanced",
        ),
        capital_promotion=MagicMock(),
        trading_gate=TradingGate(
            can_trade=False,
            reason="kill_switch",
            explanation="Kill switch active.",
        ),
        exchange_score_multiplier=Decimal("1"),
        explanation="blocked",
    )
    opportunities = [
        RankedOpportunity(
            market="BTC-EUR",
            narrative_id="institutional_adoption",
            conviction_score=Decimal("95"),
            expected_growth_score=Decimal("90"),
            blocked=False,
            explanation="historical event bullish",
            components={"event_support_score": "1"},
        )
    ]
    adjusted = service.apply_to_opportunities(opportunities, report, set())
    assert adjusted == []


def test_no_trade_forced_by_ranking_threshold() -> None:
    settings = _settings(alpha_min_conviction_score=99.0)
    intel = MagicMock()
    intel.samples = 50
    intel.expected_direction = "bullish"
    intel.event_support_score = Decimal("1")
    catalyst, narrative, evidence, _ = apply_historical_adjustments(
        settings,
        catalyst_score=Decimal("70"),
        narrative_strength=Decimal("70"),
        historical_evidence=Decimal("70"),
        intelligence=intel,
    )
    combined = (catalyst + narrative + evidence) / Decimal("3")
    assert combined < Decimal("99")


@pytest.mark.asyncio
async def test_decision_analytics_records_historical_evidence(db_session, event_tables) -> None:
    async with engine.connect() as conn:

        def _require_analytics(sync_conn) -> None:
            if "decision_analytics" not in sa.inspect(sync_conn).get_table_names():
                pytest.skip("migration 009 not applied")

        await conn.run_sync(_require_analytics)

    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    rank_result = {
        "all_evaluated": [
            {
                "market": "BTC-EUR",
                "conviction_score": "62.0",
                "blocked": False,
                "explanation": "test",
                "components": {},
                "event_intelligence": {
                    "historical_confidence": "0.71",
                    "event_support_score": "0.65",
                    "samples": 18,
                },
            }
        ],
        "event_intelligence": {
            "historical_confidence": "0.71",
            "event_support_score": "0.65",
            "samples": 18,
        },
    }
    row = await service.record_decision(
        decision_id="evt-dec-1",
        correlation_id="corr-evt",
        status="idle",
        reason="below_min_conviction_after_ranking",
        rank_result=rank_result,
    )
    assert row.historical_confidence == Decimal("0.71")
    assert row.event_support_score == Decimal("0.65")
    assert row.event_sample_count == 18
    candidates = await service.get_candidates_for_decision("evt-dec-1")
    assert candidates[0].historical_confidence == Decimal("0.71")


@pytest.mark.asyncio
async def test_events_api_types_and_classify() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        types_resp = await client.get("/events/types")
        assert types_resp.status_code == 200
        assert types_resp.json()["count"] == len(EVENT_TYPES)

        classify_resp = await client.post(
            "/events/classify",
            json={"headline": "SEC charges exchange with fraud", "region": "us"},
        )
        assert classify_resp.status_code == 200
        assert classify_resp.json()["classification"]["event_type"] == "sec_action"


@pytest.mark.asyncio
async def test_similarity_engine_with_stored_events(db_session, event_tables) -> None:
    settings = _settings()
    store = HistoricalEventStore(db_session)
    await store.import_events(
        [
            EventImportItem(
                event_type="cpi_hot",
                headline="CPI hot inflation surprise",
                source="test",
                region="us",
                event_timestamp=datetime(2024, 3, 1, tzinfo=UTC),
                metadata_json={"narrative_tags": ["macro"]},
                impacts=(),
            )
        ]
    )
    current = classify_headline("Hot CPI inflation above expectations", region="us")
    engine = EventSimilarityEngine(db_session, settings)
    matches = await engine.find_similar(current)
    assert len(matches) >= 1
    assert matches[0].event_type == "cpi_hot"


def test_opportunity_dict_includes_event_intelligence() -> None:
    opp_dict = OpportunityRankingEngine._opportunity_dict(
        RankedOpportunity(
            market="BTC-EUR",
            narrative_id="macro",
            conviction_score=Decimal("70"),
            expected_growth_score=Decimal("65"),
            blocked=False,
            explanation="x",
            components={"historical_confidence": "0.5"},
        ),
        event_intelligence={"samples": 5, "expected_direction": "bearish"},
    )
    assert opp_dict["event_intelligence"]["samples"] == 5

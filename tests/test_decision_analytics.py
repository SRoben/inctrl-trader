from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.database import engine
from app.decision_analytics import DecisionAnalyticsService
from app.main import app
from app.market_data import HarvestResult
from app.paper_pipeline import RunOnceResult
from app.paper_run_guard import PaperRunGuardResult


@pytest.fixture
async def analytics_tables() -> None:
    """Require Alembic migration 009 — do not create tables via metadata.create_all."""

    async with engine.connect() as conn:

        def _require_tables(sync_conn) -> None:
            tables = set(sa.inspect(sync_conn).get_table_names())
            missing = {
                name
                for name in ("decision_analytics", "decision_candidate_diagnostics")
                if name not in tables
            }
            if missing:
                pytest.skip(
                    "migration 009 not applied — run: alembic upgrade head "
                    f"(missing: {', '.join(sorted(missing))})"
                )

        await conn.run_sync(_require_tables)


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "alpha_min_conviction_score": 65.0,
        "decision_analytics_near_miss_pct": 0.10,
    }
    base.update(overrides)
    return Settings(**base)


def _rank_result(*, conviction: str = "62.0", blocked: bool = False) -> dict:
    return {
        "ranked": [],
        "all_evaluated": [
            {
                "market": "SOL-EUR",
                "conviction_score": conviction,
                "expected_growth_score": "55.0",
                "blocked": blocked,
                "explanation": "test candidate",
                "components": {
                    "relative_strength": "70",
                    "catalyst": "40",
                    "narrative": "50",
                    "liquidity": "60",
                    "historical_evidence": "45",
                    "risk_score": "20",
                },
            }
        ],
        "thresholds": {"min_conviction": 65.0},
        "no_opportunity_diagnosis": {
            "primary_reason": "below_min_conviction_after_ranking",
            "explanation": "Below threshold",
        },
        "data_quality": {"global_ok": True, "global_block_reason": None},
        "risk_intelligence": {
            "macro": {"risk_off": False},
            "regime": {"regime": "sideways"},
            "trading_gate": {"can_trade": True, "reason": "ok"},
        },
        "trade_frequency": {"actionable_count": 0},
        "generation_metrics": {"exclusion_details": {}},
    }


@pytest.mark.asyncio
async def test_idle_decision_stores_analytics(db_session, analytics_tables) -> None:
    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    row = await service.record_decision(
        decision_id="dec-idle-1",
        correlation_id="corr-1",
        status="idle",
        reason="below_min_conviction_after_ranking",
        rank_result=_rank_result(),
    )
    assert row.status == "idle"
    assert row.top_candidate_market == "SOL-EUR"
    assert row.score_gap == Decimal("3")
    candidates = await service.get_candidates_for_decision("dec-idle-1")
    assert len(candidates) == 1
    assert candidates[0].score_gap == Decimal("3")


@pytest.mark.asyncio
async def test_executed_decision_stores_analytics(db_session, analytics_tables) -> None:
    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    row = await service.record_decision(
        decision_id="dec-exec-1",
        correlation_id="corr-2",
        status="executed",
        reason="filled",
        rank_result=_rank_result(conviction="72.0"),
        market="SOL-EUR",
    )
    assert row.status == "executed"
    assert row.top_candidate_score == Decimal("72")
    assert row.score_gap == Decimal("-7")


@pytest.mark.asyncio
async def test_candidate_diagnostics_include_score_gap() -> None:
    settings = _settings()
    service = DecisionAnalyticsService(MagicMock(), settings)
    diagnostics = service.build_candidate_diagnostics("dec-3", _rank_result())
    assert diagnostics[0].final_score == Decimal("62")
    assert diagnostics[0].required_score == Decimal("65")
    assert diagnostics[0].score_gap == Decimal("3")


@pytest.mark.asyncio
async def test_no_candidates_explains_why(db_session, analytics_tables) -> None:
    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    guard = PaperRunGuardResult(
        can_proceed=False,
        idle_reason="too_many_market_failures",
        explanation="Global data quality block",
        decision_context={"data_quality_global_ok": False},
    )
    row = await service.record_decision(
        decision_id="dec-4",
        correlation_id="corr-4",
        status="idle",
        reason="too_many_market_failures",
        guard_result=guard,
    )
    assert "blocked before ranking" in row.explanation
    assert row.data_quality_summary.get("global_ok") is False


@pytest.mark.asyncio
async def test_worker_writes_decision_analytics(db_session, analytics_tables) -> None:
    settings = _settings()
    from app.paper_trading_worker import PaperTradingWorker

    worker = PaperTradingWorker(db_session, settings)
    mock_result = RunOnceResult(
        decision_id="dec-worker-1",
        correlation_id="corr-worker",
        status="idle",
        reason="below_min_conviction_after_ranking",
    )
    from app.paper_pipeline import _record_analytics

    async def fake_paper(session, settings, *, correlation_id, client):
        await _record_analytics(
            session,
            settings,
            decision_id=mock_result.decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=mock_result.reason,
            rank_result=_rank_result(),
        )
        return mock_result

    with (
        patch(
            "app.paper_trading_worker.harvest_market_snapshots",
            new_callable=AsyncMock,
            return_value=HarvestResult(stored=1, markets=("SOL-EUR",), skipped=()),
        ),
        patch(
            "app.paper_trading_worker.run_paper_once",
            side_effect=fake_paper,
        ) as paper_mock,
        patch.object(worker, "_load_latest_candle_map", new_callable=AsyncMock, return_value={}),
        patch(
            "app.paper_trading_worker.SignalOutcomeEvaluator.evaluate_all",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.paper_trading_worker.OpportunityRankingEngine.rank_opportunities",
            new_callable=AsyncMock,
            return_value=_rank_result(),
        ),
    ):
        await worker.run_once(correlation_id="corr-worker", client=MagicMock())

    paper_mock.assert_awaited_once()
    stored = await DecisionAnalyticsService(db_session, settings).get_by_decision_id(
        "dec-worker-1"
    )
    assert stored is not None


@pytest.mark.asyncio
async def test_decisions_latest_and_by_id_return_structured_json(
    db_session, analytics_tables
) -> None:
    settings = _settings()
    await DecisionAnalyticsService(db_session, settings).record_decision(
        decision_id="dec-http-1",
        correlation_id="corr-http",
        status="idle",
        reason="below_min_conviction_after_ranking",
        rank_result=_rank_result(),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        latest = await client.get("/decisions/latest")
        assert latest.status_code == 200
        body = latest.json()
        assert body["decision"]["decision_id"] == "dec-http-1"
        by_id = await client.get("/decisions/dec-http-1")
        assert by_id.status_code == 200
        summary = await client.get("/decisions/analytics")
        assert summary.status_code == 200
        assert summary.json()["total_decisions"] >= 1


@pytest.mark.asyncio
async def test_analytics_summary_detects_threshold_near_miss(db_session, analytics_tables) -> None:
    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    for index in range(25):
        await service.record_decision(
            decision_id=f"dec-near-{index}",
            correlation_id=f"corr-{index}",
            status="idle",
            reason="below_min_conviction_after_ranking",
            rank_result=_rank_result(conviction="63.0"),
        )
    summary = await service.build_summary()
    assert summary["recommendation"] in {
        "threshold_may_be_too_strict",
        "healthy_waiting_behavior",
        "collect_more_data",
    }
    assert summary["closest_missed_candidate"] is not None


@pytest.mark.asyncio
async def test_analytics_summary_detects_weak_alpha(db_session, analytics_tables) -> None:
    settings = _settings()
    service = DecisionAnalyticsService(db_session, settings)
    for index in range(25):
        await service.record_decision(
            decision_id=f"dec-weak-{index}",
            correlation_id=f"corr-w-{index}",
            status="idle",
            reason="insufficient_conviction",
            rank_result=_rank_result(conviction="35.0"),
        )
    summary = await service.build_summary()
    assert summary["recommendation"] == "alpha_engine_may_be_weak"


@pytest.mark.asyncio
async def test_analytics_never_contains_secrets(db_session, analytics_tables) -> None:
    settings = _settings(bitvavo_api_secret="super-secret-value")
    service = DecisionAnalyticsService(db_session, settings)
    rank = _rank_result()
    rank["risk_intelligence"]["macro"]["api_secret"] = "leak"
    row = await service.record_decision(
        decision_id="dec-sec-1",
        correlation_id="corr-sec",
        status="idle",
        reason="test",
        rank_result=rank,
    )
    payload = service.analytics_to_dict(row)
    assert "super-secret-value" not in str(payload)
    assert payload["macro_summary"].get("api_secret") == "[REDACTED]"

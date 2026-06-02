from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import Settings
from app.data_quality import DataQualityAssessment, DataQualityService
from app.market_data import HarvestMarketError, HarvestResult, MarketHarvestError
from app.paper_pipeline import RunOnceResult
from app.paper_trading_worker import PaperTradingWorker


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "correlation_cluster_markets": "BTC-EUR,ETH-EUR",
    }
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_worker_run_once_calls_harvest_before_paper(db_session) -> None:
    settings = _settings()
    worker = PaperTradingWorker(db_session, settings)
    call_order: list[str] = []

    async def harvest_side_effect(*_args, **_kwargs):
        call_order.append("harvest")
        return HarvestResult(stored=2, markets=("BTC-EUR", "ETH-EUR"), skipped=())

    async def paper_side_effect(*_args, **_kwargs):
        call_order.append("paper")
        return RunOnceResult(
            decision_id="dec-1",
            correlation_id="corr-1",
            status="idle",
            reason="insufficient_conviction",
        )

    mock_dq = DataQualityAssessment(
        global_ok=True,
        global_block_reason=None,
        per_market_status=(),
        blocking_markets=(),
        warning_markets=(),
        tradable_markets=("BTC-EUR",),
        adaptive_thresholds=(),
        explanation="ok",
        observed_utc=datetime.now(UTC),
    )

    with (
        patch(
            "app.paper_trading_worker.harvest_market_snapshots",
            side_effect=harvest_side_effect,
        ),
        patch(
            "app.paper_trading_worker.get_latest_snapshots",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch.object(worker._data_quality, "analyze", return_value=mock_dq),
        patch(
            "app.paper_trading_worker.OpportunityRankingEngine.rank_opportunities",
            new_callable=AsyncMock,
            return_value={"ranked": [], "generation_metrics": {"actionable": 0}},
        ),
        patch(
            "app.paper_trading_worker.run_paper_once",
            side_effect=paper_side_effect,
        ),
        patch(
            "app.paper_trading_worker.SignalOutcomeEvaluator.evaluate_all",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch.object(worker, "_load_latest_candle_map", new_callable=AsyncMock, return_value={}),
    ):
        await worker.run_once(correlation_id="corr-1", client=MagicMock())

    assert call_order == ["harvest", "paper"]


@pytest.mark.asyncio
async def test_harvest_failure_returns_market_harvest_failed(db_session) -> None:
    settings = _settings()
    worker = PaperTradingWorker(db_session, settings)

    with patch(
        "app.paper_trading_worker.harvest_market_snapshots",
        new_callable=AsyncMock,
        side_effect=MarketHarvestError(
            "exchange_unavailable",
            skipped=(HarvestMarketError(market="BTC-EUR", reason="timeout"),),
        ),
    ):
        result = await worker.run_once(correlation_id="corr-2", client=MagicMock())

    assert result.reason == "market_harvest_failed"
    assert result.harvest_status == "failed"
    assert result.paper_status is None
    assert result.data_quality_reason is None


@pytest.mark.asyncio
async def test_successful_harvest_clears_stale_data_condition(db_session) -> None:
    """Fresh harvest snapshots must be used for DQ — not pre-harvest stale rows."""
    from app.models import MarketSnapshot

    settings = _settings(
        asset_whitelist="BTC-EUR",
        correlation_cluster_markets="BTC-EUR",
        alpha_benchmark_market="BTC-EUR",
        data_quality_require_eth_for_global_regime=False,
    )
    worker = PaperTradingWorker(db_session, settings)

    stale = MarketSnapshot(
        market="BTC-EUR",
        bid=Decimal("1"),
        ask=Decimal("100"),
        last=Decimal("50"),
        spread_bps=Decimal("5000"),
        volume_24h=Decimal("1"),
        source="stale",
        fetched_utc=datetime(2020, 1, 1, tzinfo=UTC),
        raw_json={},
    )
    fresh = MarketSnapshot(
        market="BTC-EUR",
        bid=Decimal("89900"),
        ask=Decimal("90100"),
        last=Decimal("90000"),
        spread_bps=Decimal("8"),
        volume_24h=Decimal("5000000"),
        source="bitvavo",
        fetched_utc=datetime.now(UTC),
        raw_json={"volumeQuote": "5000000", "volume_stored_as_quote": "true"},
    )

    analyze_snapshots: list[dict] = []

    def capture_analyze(snapshots, **kwargs):
        analyze_snapshots.append(dict(snapshots))
        return DataQualityService(settings).analyze(snapshots, **kwargs)

    async def harvest_side_effect(session, _settings, _client):
        session.add(fresh)
        await session.flush()
        return HarvestResult(stored=1, markets=("BTC-EUR",), skipped=())

    with (
        patch(
            "app.paper_trading_worker.harvest_market_snapshots",
            side_effect=harvest_side_effect,
        ),
        patch.object(worker._data_quality, "analyze", side_effect=capture_analyze),
        patch(
            "app.paper_trading_worker.OpportunityRankingEngine.rank_opportunities",
            new_callable=AsyncMock,
            return_value={"ranked": [{"market": "BTC-EUR"}], "generation_metrics": {"actionable": 1}},
        ),
        patch(
            "app.paper_trading_worker.run_paper_once",
            new_callable=AsyncMock,
            return_value=RunOnceResult(
                decision_id="dec-3",
                correlation_id="corr-3",
                status="idle",
                reason="insufficient_conviction",
            ),
        ),
        patch(
            "app.paper_trading_worker.SignalOutcomeEvaluator.evaluate_all",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch.object(worker, "_load_latest_candle_map", new_callable=AsyncMock, return_value={}),
    ):
        db_session.add(stale)
        await db_session.flush()
        result = await worker.run_once(correlation_id="corr-3", client=MagicMock())

    assert len(analyze_snapshots) == 1
    assert analyze_snapshots[0]["BTC-EUR"].fetched_utc.year >= 2024
    assert result.harvest_status == "ok"
    assert result.data_quality_global_ok is True
    assert result.reason != "too_many_market_failures"


@pytest.mark.asyncio
async def test_data_quality_failure_after_harvest_reported_explicitly(db_session) -> None:
    settings = _settings()
    worker = PaperTradingWorker(db_session, settings)

    mock_dq = DataQualityAssessment(
        global_ok=False,
        global_block_reason="too_many_market_failures",
        per_market_status=(),
        blocking_markets=("BTC-EUR",),
        warning_markets=(),
        tradable_markets=(),
        adaptive_thresholds=(),
        explanation="blocked",
        observed_utc=datetime.now(UTC),
    )

    with (
        patch(
            "app.paper_trading_worker.harvest_market_snapshots",
            new_callable=AsyncMock,
            return_value=HarvestResult(stored=1, markets=("BTC-EUR",), skipped=()),
        ),
        patch(
            "app.paper_trading_worker.get_latest_snapshots",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch.object(worker._data_quality, "analyze", return_value=mock_dq),
        patch(
            "app.paper_trading_worker.OpportunityRankingEngine.rank_opportunities",
            new_callable=AsyncMock,
            return_value={"ranked": [], "generation_metrics": {"actionable": 0}},
        ),
        patch(
            "app.paper_trading_worker.run_paper_once",
            new_callable=AsyncMock,
            return_value=RunOnceResult(
                decision_id="dec-4",
                correlation_id="corr-4",
                status="idle",
                reason="too_many_market_failures",
            ),
        ),
        patch(
            "app.paper_trading_worker.SignalOutcomeEvaluator.evaluate_all",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch.object(worker, "_load_latest_candle_map", new_callable=AsyncMock, return_value={}),
    ):
        result = await worker.run_once(correlation_id="corr-4", client=MagicMock())

    assert result.harvest_status == "ok"
    assert result.data_quality_global_ok is False
    assert result.data_quality_reason == "too_many_market_failures"
    assert result.reason == "too_many_market_failures"
    assert result.paper_reason == "too_many_market_failures"

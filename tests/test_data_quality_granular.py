from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import Settings
from app.data_quality import DataQualityService, analyze_data_quality, validate_snapshot
from app.models import MarketSnapshot
from app.paper_pipeline import run_paper_once


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "asset_whitelist": "BTC-EUR,ETH-EUR,SOL-EUR,DOGE-EUR",
        "market_data_stale_seconds": 120.0,
        "max_spread_bps": 50.0,
        "data_quality_min_volume_24h_eur": 1000.0,
        "data_quality_global_failure_threshold_percent": 0.50,
        "data_quality_abnormal_volume_blocks": False,
        "data_quality_require_btc_for_global_regime": True,
        "data_quality_require_eth_for_global_regime": True,
        "alpha_benchmark_market": "BTC-EUR",
        "paper_min_confidence_score": 0.01,
    }
    base.update(overrides)
    return Settings(**base)


def _snapshot(
    market: str = "BTC-EUR",
    *,
    age_seconds: float = 0,
    spread: str = "10",
    volume: str = "500000",
    bid: str = "100",
    ask: str = "100.1",
    last: str = "100.05",
) -> MarketSnapshot:
    return MarketSnapshot(
        market=market,
        bid=Decimal(bid),
        ask=Decimal(ask),
        last=Decimal(last),
        spread_bps=Decimal(spread),
        volume_24h=Decimal(volume),
        source="test",
        fetched_utc=datetime.now(UTC) - timedelta(seconds=age_seconds),
        raw_json={},
    )


def test_one_abnormal_volume_does_not_block_all_trading() -> None:
    settings = _settings()
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR"),
        "ETH-EUR": _snapshot("ETH-EUR"),
        "SOL-EUR": _snapshot("SOL-EUR", volume="50"),
        "DOGE-EUR": _snapshot("DOGE-EUR"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert "SOL-EUR" in assessment.warning_markets
    assert "SOL-EUR" not in assessment.blocking_markets
    assert "BTC-EUR" in assessment.tradable_markets
    assert "DOGE-EUR" in assessment.tradable_markets
    assert "abnormal_volume" in assessment.explanation or "Warnings" in assessment.explanation


def test_stale_btc_blocks_global_regime_when_configured() -> None:
    settings = _settings(
        market_data_stale_seconds=60.0,
        data_quality_require_btc_for_global_regime=True,
    )
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR", age_seconds=300),
        "ETH-EUR": _snapshot("ETH-EUR"),
        "SOL-EUR": _snapshot("SOL-EUR"),
        "DOGE-EUR": _snapshot("DOGE-EUR"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is False
    assert assessment.global_block_reason == "benchmark_btc_invalid"
    assert "BTC-EUR" in assessment.blocking_markets


def test_stale_btc_ignored_when_not_required_for_global() -> None:
    settings = _settings(
        market_data_stale_seconds=60.0,
        data_quality_require_btc_for_global_regime=False,
        data_quality_require_eth_for_global_regime=False,
    )
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR", age_seconds=300),
        "ETH-EUR": _snapshot("ETH-EUR"),
        "SOL-EUR": _snapshot("SOL-EUR"),
        "DOGE-EUR": _snapshot("DOGE-EUR"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert "BTC-EUR" in assessment.blocking_markets
    assert "ETH-EUR" in assessment.tradable_markets


def test_abnormal_spread_blocks_specific_market_only() -> None:
    settings = _settings(max_spread_bps=20.0)
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR"),
        "ETH-EUR": _snapshot("ETH-EUR"),
        "SOL-EUR": _snapshot("SOL-EUR", spread="80"),
        "DOGE-EUR": _snapshot("DOGE-EUR"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert assessment.blocking_markets == ("SOL-EUR",)
    assert "SOL-EUR" not in assessment.tradable_markets
    assert "ETH-EUR" in assessment.tradable_markets


def test_too_many_failed_markets_blocks_global_trading() -> None:
    settings = _settings(
        data_quality_global_failure_threshold_percent=0.50,
        max_spread_bps=20.0,
        data_quality_require_btc_for_global_regime=False,
        data_quality_require_eth_for_global_regime=False,
    )
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR", spread="80"),
        "ETH-EUR": _snapshot("ETH-EUR", spread="80"),
        "SOL-EUR": _snapshot("SOL-EUR"),
        "DOGE-EUR": _snapshot("DOGE-EUR"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is False
    assert assessment.global_block_reason == "too_many_market_failures"


def test_abnormal_volume_escalates_with_stale_data() -> None:
    settings = _settings(
        market_data_stale_seconds=60.0,
        data_quality_abnormal_volume_blocks=False,
    )
    result = validate_snapshot(
        _snapshot("SOL-EUR", age_seconds=300, volume="1", last="100"),
        settings,
    )
    assert result.severity == "block"
    assert "stale_market_data" in result.reasons
    assert "abnormal_volume" in result.reasons


def test_abnormal_volume_blocks_when_configured() -> None:
    settings = _settings(data_quality_abnormal_volume_blocks=True)
    result = validate_snapshot(_snapshot("SOL-EUR", volume="1", last="100"), settings)
    assert result.severity == "block"
    assert result.reason == "abnormal_volume"


def test_build_status_returns_granular_fields() -> None:
    settings = _settings()
    service = DataQualityService(settings)
    status = service.build_status(
        {
            "BTC-EUR": _snapshot("BTC-EUR"),
            "ETH-EUR": _snapshot("ETH-EUR"),
            "SOL-EUR": _snapshot("SOL-EUR", volume="50"),
            "DOGE-EUR": _snapshot("DOGE-EUR"),
        }
    )
    assert status.global_ok is True
    assert status.global_block_reason is None
    assert "SOL-EUR" in status.warning_markets
    assert len(status.per_market_status) == 4
    assert status.explanation


@pytest.mark.asyncio
async def test_paper_run_once_excludes_bad_market_and_continues(db_session) -> None:
    settings = _settings(
        asset_whitelist="BTC-EUR,ETH-EUR,SOL-EUR",
        max_spread_bps=20.0,
        paper_min_confidence_score=0.01,
        data_quality_global_failure_threshold_percent=0.75,
    )
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR"),
        "ETH-EUR": _snapshot("ETH-EUR"),
        "SOL-EUR": _snapshot("SOL-EUR", spread="80"),
    }

    client = AsyncMock()
    client.exchange_name = "bitvavo"
    client.get_time = AsyncMock(return_value=MagicMock(server_time_ms=1))

    from contextlib import ExitStack

    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "app.paper_run_guard.get_latest_snapshots",
                new_callable=AsyncMock,
                return_value=snapshots,
            )
        )
        stack.enter_context(
            patch(
                "app.paper_run_guard.fetch_stored_candles",
                new_callable=AsyncMock,
                return_value=[],
            )
        )
        stack.enter_context(
            patch(
                "app.paper_pipeline.get_latest_snapshots",
                new_callable=AsyncMock,
                return_value=snapshots,
            )
        )
        stack.enter_context(
            patch(
                "app.paper_pipeline.check_exchange_health",
                new_callable=AsyncMock,
                return_value=MagicMock(
                    healthy=True,
                    reason="ok",
                    exchange="bitvavo",
                    degraded=False,
                    latency_ms=50,
                    recent_failures=0,
                    timeout_count=0,
                    rate_limit_count=0,
                    score_multiplier=Decimal("1"),
                    explanation="ok",
                    observed_utc=datetime.now(UTC),
                ),
            )
        )
        stack.enter_context(
            patch(
                "app.paper_pipeline.check_clock_drift",
                new_callable=AsyncMock,
                return_value=MagicMock(
                    ok=True,
                    reason="ok",
                    drift_ms=1,
                    local_time_ms=1,
                    exchange_time_ms=1,
                ),
            )
        )
        stack.enter_context(
            patch(
                "app.paper_pipeline.check_circuit_breakers",
                new_callable=AsyncMock,
                return_value=MagicMock(ok=True, reason="ok", breaker_type=None),
            )
        )
        stack.enter_context(
            patch(
                "app.paper_pipeline.run_risk_checks",
                new_callable=AsyncMock,
                return_value=MagicMock(approved=True, reason="approved"),
            )
        )
        mock_engine_cls = stack.enter_context(patch("app.paper_pipeline.PaperTradingEngine"))
        mock_engine = AsyncMock()
        mock_engine.execute = AsyncMock(
            return_value=MagicMock(status="filled", reason="paper_fill")
        )
        mock_engine_cls.return_value = mock_engine
        result = await run_paper_once(
            db_session,
            settings,
            correlation_id="dq-granular-test",
            client=client,
        )

    assert result.status in {"executed", "rejected"}
    assert result.market != "SOL-EUR"
    assert result.reason != "high_spread"

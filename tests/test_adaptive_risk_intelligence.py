from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.adaptive_risk_profile import AdaptiveRiskProfileService
from app.circuit_breakers import (
    detect_flash_crash,
    is_asset_kill_switch_active,
    set_asset_kill_switch,
)
from app.config import Settings
from app.correlation_engine import CorrelationEngine
from app.data_quality import DataQualityService
from app.drawdown_protection import DrawdownStatus
from app.exchange_health import ExchangeHealthService, ExchangeHealthStatus
from app.live_trading import LiveTradingDisabledError, LiveTradingEngine
from app.macro_context import IMPACT_HINTS, MacroContext, MacroContextService
from app.market_regime import MarketRegimeDetector, RegimeDetection
from app.models import HistoricalCandle, MarketSnapshot
from app.risk_intelligence import RiskIntelligenceService
from app.trade_frequency_controller import RankedOpportunity


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "regime_min_candles": 20,
        "regime_risk_off_opportunity_multiplier": 0.5,
        "correlation_high_threshold": 0.70,
        "correlation_allocation_penalty": 0.50,
        "correlation_insufficient_penalty": 0.70,
        "drawdown_protection_start_pct": 0.05,
        "drawdown_protection_max_pct": 0.20,
        "drawdown_block_new_entries_pct": 0.10,
        "drawdown_position_scale_min": 0.25,
        "market_data_stale_seconds": 120.0,
        "flash_crash_threshold_pct": 0.08,
        "risk_small_account_eur": 1000.0,
        "risk_large_account_eur": 10000.0,
        "live_trading_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)


def _health(**kwargs) -> ExchangeHealthStatus:
    defaults = {
        "exchange": "bitvavo",
        "healthy": True,
        "degraded": False,
        "latency_ms": 100,
        "recent_failures": 0,
        "timeout_count": 0,
        "rate_limit_count": 0,
        "score_multiplier": Decimal("1"),
        "reason": "ok",
        "explanation": "ok",
        "observed_utc": datetime.now(UTC),
    }
    defaults.update(kwargs)
    return ExchangeHealthStatus(**defaults)


def _candles(closes: list[str], *, market: str = "BTC-EUR") -> list[HistoricalCandle]:
    rows: list[HistoricalCandle] = []
    for close in closes:
        value = Decimal(close)
        rows.append(
            HistoricalCandle(
                exchange="bitvavo",
                market=market,
                timeframe="1h",
                open=value,
                high=value * Decimal("1.01"),
                low=value * Decimal("0.99"),
                close=value,
                volume=Decimal("1000"),
                candle_start_utc=datetime.now(UTC),
                collected_utc=datetime.now(UTC),
            )
        )
    return rows


def _snapshot(market: str = "BTC-EUR", *, age_seconds: float = 0, spread: str = "10") -> MarketSnapshot:
    return MarketSnapshot(
        market=market,
        bid=Decimal("100"),
        ask=Decimal("100.1"),
        last=Decimal("100.05"),
        spread_bps=Decimal(spread),
        volume_24h=Decimal("500000"),
        source="test",
        fetched_utc=datetime.now(UTC) - timedelta(seconds=age_seconds),
        raw_json={},
    )


def _regime(**kwargs) -> RegimeDetection:
    defaults = {
        "regime": "bull",
        "confidence": Decimal("0.8"),
        "observed_utc": datetime.now(UTC),
        "insufficient_data": False,
        "tags": ("risk_on",),
        "return_pct": Decimal("0.10"),
        "volatility": Decimal("0.02"),
        "opportunity_multiplier": Decimal("1.0"),
        "explanation": "test regime",
    }
    defaults.update(kwargs)
    return RegimeDetection(**defaults)


def _macro(risk_off: bool = False) -> MacroContext:
    mult = Decimal("0.5") if risk_off else Decimal("1")
    return MacroContext(
        composite_sentiment=Decimal("-0.5") if risk_off else Decimal("0.2"),
        composite_risk_impact=Decimal("0.7") if risk_off else Decimal("0.2"),
        risk_off=risk_off,
        event_count=1 if risk_off else 0,
        active_events=(),
        by_category={},
        explanation="test macro",
        opportunity_multiplier=mult,
    )


def _drawdown(**kwargs) -> DrawdownStatus:
    defaults = {
        "peak_value_eur": Decimal("1000"),
        "current_value_eur": Decimal("900"),
        "drawdown_pct": Decimal("0"),
        "daily_drawdown_pct": Decimal("0"),
        "weekly_drawdown_pct": Decimal("0"),
        "monthly_drawdown_pct": Decimal("0"),
        "position_scale": Decimal("1"),
        "protection_active": False,
        "block_new_entries": False,
        "explanation": "test drawdown",
        "observed_utc": datetime.now(UTC),
    }
    defaults.update(kwargs)
    return DrawdownStatus(**defaults)


def test_regime_insufficient_data() -> None:
    settings = _settings()
    detector = MarketRegimeDetector(settings)
    result = detector.detect(_candles(["100"] * 5))
    assert result.regime == "insufficient_data"
    assert result.insufficient_data is True
    assert result.explanation


def test_bull_regime_classification() -> None:
    settings = _settings()
    detector = MarketRegimeDetector(settings)
    rising = _candles([str(100 + i) for i in range(30)])
    result = detector.detect(rising)
    assert result.regime == "bull"
    assert result.confidence > Decimal("0")


def test_bear_risk_off_regime() -> None:
    settings = _settings()
    detector = MarketRegimeDetector(settings)
    falling = _candles([str(100 - i) for i in range(30)])
    result = detector.detect(falling, macro_risk_off=True)
    assert result.regime == "bear"
    assert "risk_off" in result.tags


def test_macro_risk_off_reduces_opportunities() -> None:
    from app.adaptive_risk_profile import RiskProfile

    settings = _settings()
    service = RiskIntelligenceService.__new__(RiskIntelligenceService)
    service._correlation = CorrelationEngine(settings)
    service._settings = settings
    regime = _regime(regime="bear", tags=("risk_off",), opportunity_multiplier=Decimal("0.5"))
    report = type(
        "Report",
        (),
        {
            "trading_gate": type("Gate", (), {"can_trade": True})(),
            "regime": regime,
            "macro": _macro(risk_off=True),
            "risk_profile": RiskProfile(
                risk_tier="survival",
                tier="survival",
                position_scale=Decimal("0.5"),
                max_position_percent=Decimal("0.1"),
                max_daily_loss_percent=Decimal("0.1"),
                max_weekly_loss_percent=Decimal("0.2"),
                max_open_positions=2,
                aggression_level=Decimal("0.4"),
                conviction_adjustment=Decimal("-5"),
                max_open_positions_scale=Decimal("0.5"),
                explanation="survival",
            ),
            "correlation": CorrelationEngine(settings).analyze({}),
            "drawdown": _drawdown(),
            "exchange_score_multiplier": Decimal("1"),
        },
    )()
    opps = [
        RankedOpportunity(
            market="BTC-EUR",
            narrative_id="t",
            conviction_score=Decimal("75"),
            expected_growth_score=Decimal("80"),
            blocked=False,
            explanation="test",
            components={},
        )
    ]
    adjusted = RiskIntelligenceService.apply_to_opportunities(service, opps, report, set())
    assert adjusted[0].expected_growth_score < Decimal("80")


def test_high_correlation_cluster_detection() -> None:
    settings = _settings()
    engine = CorrelationEngine(settings)
    candles = _candles([str(100 + i) for i in range(30)])
    analysis = engine.analyze(
        {m: candles for m in settings.correlation_cluster_markets_list[:4]}
    )
    assert analysis.highly_correlated is True
    assert len(analysis.high_correlation_clusters) >= 1


def test_insufficient_correlation_data_safe() -> None:
    settings = _settings()
    analysis = CorrelationEngine(settings).analyze({})
    assert analysis.status == "insufficient_data"
    assert analysis.allocation_multiplier < Decimal("1")


def test_degraded_exchange_health_blocks() -> None:
    service = ExchangeHealthService.__new__(ExchangeHealthService)
    status = _health(healthy=False, score_multiplier=Decimal("0"))
    assert ExchangeHealthService.can_trade(service, status) is False


def test_stale_data_blocks_trading() -> None:
    settings = _settings(
        market_data_stale_seconds=60.0,
        asset_whitelist="BTC-EUR",
    )
    service = DataQualityService(settings)
    assert service.can_trade({"BTC-EUR": _snapshot(age_seconds=300)}) is False


def test_abnormal_spread_blocks() -> None:
    settings = _settings(
        max_spread_bps=20.0,
        asset_whitelist="BTC-EUR,ETH-EUR,SOL-EUR",
    )
    service = DataQualityService(settings)
    assessment = service.analyze(
        {
            "BTC-EUR": _snapshot("BTC-EUR"),
            "ETH-EUR": _snapshot("ETH-EUR"),
            "SOL-EUR": _snapshot("SOL-EUR", spread="50"),
        }
    )
    assert assessment.global_ok is True
    assert "SOL-EUR" in assessment.blocking_markets
    assert "BTC-EUR" in assessment.tradable_markets


def test_flash_crash_detected() -> None:
    settings = _settings()
    candles = _candles(["100", "90"])
    result = detect_flash_crash(candles, settings)
    assert result is not None
    assert result.breaker_type == "flash_crash"


def test_drawdown_reduces_aggression() -> None:
    settings = _settings()
    profile = AdaptiveRiskProfileService(settings).resolve(
        _regime(),
        _macro(),
        _drawdown(drawdown_pct=Decimal("0.15"), block_new_entries=True, position_scale=Decimal("0.4")),
        portfolio_value=Decimal("500"),
    )
    assert profile.risk_tier in {"protection", "preservation"}
    assert profile.aggression_level <= Decimal("0.75")


def test_small_wallet_can_be_aggressive() -> None:
    settings = _settings()
    profile = AdaptiveRiskProfileService(settings).resolve(
        _regime(regime="bull", tags=("risk_on",)),
        _macro(),
        _drawdown(),
        portfolio_value=Decimal("500"),
    )
    assert profile.aggression_level >= Decimal("0.55")


def test_large_wallet_more_protective() -> None:
    settings = _settings()
    small = AdaptiveRiskProfileService(settings).resolve(
        _regime(regime="bull", tags=("risk_on",)),
        _macro(),
        _drawdown(),
        portfolio_value=Decimal("500"),
    )
    large = AdaptiveRiskProfileService(settings).resolve(
        _regime(regime="bull", tags=("risk_on",)),
        _macro(),
        _drawdown(),
        portfolio_value=Decimal("20000"),
    )
    assert large.aggression_level < small.aggression_level


def test_no_live_trading_enabled() -> None:
    import asyncio

    engine = LiveTradingEngine()
    with pytest.raises(LiveTradingDisabledError):
        asyncio.run(engine.place_order())


@pytest.mark.asyncio
async def test_capital_promotion_fresh_not_live_ready(db_session) -> None:
    from app.capital_promotion import CapitalPromotionFramework

    settings = _settings()
    framework = CapitalPromotionFramework(db_session, settings)
    status = await framework.evaluate(
        portfolio_value=Decimal("500"),
        regime=_regime(),
        drawdown=_drawdown(),
    )
    assert status.auto_increase is False
    assert settings.live_trading_enabled is False
    assert len(status.failed_checks) >= 3
    assert "paper_validation_complete" in status.failed_checks
    assert status.recommended_capital_limit == "paper_only"
    assert status.current_status == "paper_only"
    assert status.explanation


@pytest.mark.asyncio
async def test_endpoint_structured_json(db_session) -> None:
    from httpx import ASGITransport, AsyncClient

    from app.database import get_session
    from app.main import app

    async def override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = override_get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            for path in (
                "/market/calendar/status",
                "/risk/circuit-breakers",
            ):
                response = await client.get(path)
                assert response.status_code == 200
                body = response.json()
                assert "explanation" in body or "notes" in body
    finally:
        app.dependency_overrides.clear()


def test_all_explanations_present() -> None:
    settings = _settings()
    detector = MarketRegimeDetector(settings)
    result = detector.detect(_candles([str(100 + i) for i in range(25)]))
    assert result.explanation


def test_impact_hints_supported() -> None:
    assert "bearish_crypto" in IMPACT_HINTS
    assert "risk_off" in IMPACT_HINTS


@pytest.mark.asyncio
async def test_per_asset_kill_switch_blocks(db_session) -> None:
    await set_asset_kill_switch(db_session, "DOGE-EUR", True, "test")
    assert await is_asset_kill_switch_active(db_session, "DOGE-EUR") is True


@pytest.mark.asyncio
async def test_manual_macro_validation(db_session) -> None:
    settings = _settings()
    service = MacroContextService(db_session, settings)
    row = await service.ingest_manual(
        headline="Fed holds rates",
        source="manual",
        region="us",
        impact_hint="risk_off",
        confidence=Decimal("0.9"),
    )
    assert row.impact_hint == "risk_off"
    context = await service.build_context()
    assert context.risk_off is True
    assert context.explanation


def test_market_calendar_status_response() -> None:
    from unittest.mock import MagicMock

    from app.market_calendar import MarketCalendarService

    settings = _settings()
    service = MarketCalendarService(MagicMock(), settings)
    status = service.session_status()
    assert status.crypto_status == "always_open"
    assert status.timezone == "Europe/Amsterdam"
    assert "approximate" in status.notes.lower()

@pytest.mark.asyncio
async def test_global_kill_switch_blocks_paper_run_once(db_session) -> None:
    from app.circuit_breakers import set_kill_switch
    from app.paper_pipeline import run_paper_once

    settings = _settings()
    await set_kill_switch(db_session, True, "test kill")
    client = AsyncMock()
    client.exchange_name = "bitvavo"
    client.get_time = AsyncMock(return_value=MagicMock(server_time_ms=1))
    with patch("app.paper_run_guard.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
        mock_snaps.return_value = {"BTC-EUR": _snapshot()}
        result = await run_paper_once(
            db_session,
            settings,
            correlation_id="test-corr",
            client=client,
        )
        assert result.status == "idle"
        assert result.reason == "kill_switch_active"

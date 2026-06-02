from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.adaptive_risk_profile import AdaptiveRiskProfileService, RiskProfile
from app.capital_promotion import CapitalPromotionFramework
from app.config import Settings
from app.correlation_engine import CorrelationEngine
from app.data_quality import DataQualityService
from app.drawdown_protection import DrawdownStatus
from app.exchange_health import ExchangeHealthService, ExchangeHealthStatus
from app.macro_context import MacroContext
from app.market_regime import MarketRegimeDetector, RegimeDetection
from app.models import HistoricalCandle, MarketSnapshot
from app.risk_intelligence import RiskIntelligenceService
from app.trade_frequency_controller import RankedOpportunity


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "regime_risk_off_opportunity_multiplier": 0.5,
        "correlation_high_threshold": 0.70,
        "correlation_allocation_penalty": 0.50,
        "drawdown_protection_start_pct": 0.05,
        "drawdown_protection_max_pct": 0.20,
        "drawdown_position_scale_min": 0.25,
        "market_data_stale_seconds": 120.0,
        "risk_small_account_eur": 1000.0,
        "risk_large_account_eur": 10000.0,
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


def _snapshot(market: str = "BTC-EUR", *, age_seconds: float = 0) -> MarketSnapshot:
    fetched = datetime.now(UTC) - timedelta(seconds=age_seconds)
    return MarketSnapshot(
        market=market,
        bid=Decimal("100"),
        ask=Decimal("100.1"),
        last=Decimal("100.05"),
        spread_bps=Decimal("10"),
        volume_24h=Decimal("500000"),
        source="test",
        fetched_utc=fetched,
        raw_json={},
    )


def _regime(primary: str = "bull", tags: tuple[str, ...] = ("risk_on",)) -> RegimeDetection:
    return RegimeDetection(
        regime=primary,
        confidence=Decimal("0.8"),
        observed_utc=datetime.now(UTC),
        insufficient_data=False,
        tags=tags,
        return_pct=Decimal("0.10"),
        volatility=Decimal("0.02"),
        opportunity_multiplier=Decimal("1.0"),
        explanation="test regime",
    )


def _macro(risk_off: bool = False) -> MacroContext:
    return MacroContext(
        composite_sentiment=Decimal("-0.5") if risk_off else Decimal("0.2"),
        composite_risk_impact=Decimal("0.7") if risk_off else Decimal("0.2"),
        risk_off=risk_off,
        event_count=1 if risk_off else 0,
        active_events=(),
        by_category={},
        explanation="test macro",
        opportunity_multiplier=Decimal("0.5") if risk_off else Decimal("1"),
    )


def _drawdown(pct: str = "0", scale: str = "1") -> DrawdownStatus:
    return DrawdownStatus(
        peak_value_eur=Decimal("1000"),
        current_value_eur=Decimal("900"),
        drawdown_pct=Decimal(pct),
        daily_drawdown_pct=Decimal("0"),
        weekly_drawdown_pct=Decimal("0"),
        monthly_drawdown_pct=Decimal("0"),
        position_scale=Decimal(scale),
        protection_active=Decimal(pct) > Decimal("0"),
        block_new_entries=Decimal(pct) >= Decimal("0.10"),
        explanation="test drawdown",
        observed_utc=datetime.now(UTC),
    )


def _profile(**kwargs) -> RiskProfile:
    defaults = {
        "risk_tier": "survival",
        "tier": "survival",
        "position_scale": Decimal("0.5"),
        "max_position_percent": Decimal("0.1"),
        "max_daily_loss_percent": Decimal("0.1"),
        "max_weekly_loss_percent": Decimal("0.2"),
        "max_open_positions": 2,
        "aggression_level": Decimal("0.4"),
        "conviction_adjustment": Decimal("-5"),
        "max_open_positions_scale": Decimal("0.5"),
        "explanation": "survival",
    }
    defaults.update(kwargs)
    return RiskProfile(**defaults)


def _opportunity(market: str, growth: str = "80") -> RankedOpportunity:
    return RankedOpportunity(
        market=market,
        narrative_id="test",
        conviction_score=Decimal("75"),
        expected_growth_score=Decimal(growth),
        blocked=False,
        explanation="test opportunity",
        components={},
    )


def test_risk_off_reduces_opportunities() -> None:
    settings = _settings()
    service = RiskIntelligenceService.__new__(RiskIntelligenceService)
    service._correlation = CorrelationEngine(settings)
    service._settings = settings

    regime = _regime(primary="bear", tags=("risk_off",))
    regime = RegimeDetection(
        regime="bear",
        confidence=Decimal("0.8"),
        observed_utc=datetime.now(UTC),
        insufficient_data=False,
        tags=("risk_off",),
        return_pct=Decimal("-0.10"),
        volatility=Decimal("0.05"),
        opportunity_multiplier=Decimal("0.5"),
        explanation="risk off",
    )

    report = type(
        "Report",
        (),
        {
            "trading_gate": type("Gate", (), {"can_trade": True})(),
            "regime": regime,
            "macro": _macro(risk_off=True),
            "risk_profile": _profile(),
            "correlation": CorrelationEngine(settings).analyze({}),
            "exchange_score_multiplier": Decimal("1"),
            "drawdown": _drawdown(),
        },
    )()

    opps = [_opportunity("BTC-EUR", "80")]
    adjusted = RiskIntelligenceService.apply_to_opportunities(service, opps, report, set())
    assert adjusted[0].expected_growth_score < Decimal("80")


def test_high_correlation_reduces_allocation() -> None:
    settings = _settings()
    engine = CorrelationEngine(settings)
    candles = _candles([str(100 + i) for i in range(30)])
    analysis = engine.analyze(
        {
            "BTC-EUR": candles,
            "ETH-EUR": candles,
            "SOL-EUR": candles,
            "AVAX-EUR": candles,
        }
    )
    assert analysis.highly_correlated is True
    assert analysis.allocation_multiplier < Decimal("1")


def test_drawdown_reduces_risk() -> None:
    settings = _settings()
    profile_service = AdaptiveRiskProfileService(settings)
    profile = profile_service.resolve(
        _regime(),
        _macro(),
        _drawdown("0.15", "0.40"),
        portfolio_value=Decimal("500"),
    )
    assert profile.tier in {"protection", "preservation"}
    assert profile.position_scale <= Decimal("0.40")


def test_exchange_instability_blocks_trading() -> None:
    status = _health(healthy=False, latency_ms=5000, reason="exchange_latency_exceeded")
    service = ExchangeHealthService.__new__(ExchangeHealthService)
    assert ExchangeHealthService.can_trade(service, status) is False


def test_stale_data_blocks_trading() -> None:
    settings = _settings(
        market_data_stale_seconds=60.0,
        asset_whitelist="BTC-EUR",
        data_quality_require_eth_for_global_regime=False,
    )
    service = DataQualityService(settings)
    stale = _snapshot(age_seconds=300)
    assert service.can_trade({"BTC-EUR": stale}) is False
    fresh = _snapshot(age_seconds=10)
    assert service.can_trade({"BTC-EUR": fresh}) is True


def test_market_regime_detects_risk_off() -> None:
    settings = _settings()
    detector = MarketRegimeDetector(settings)
    falling = _candles([str(100 - i) for i in range(35)])
    result = detector.detect(falling, macro_risk_off=True)
    assert "risk_off" in result.tags


def test_capital_promotion_never_auto_increases() -> None:
    settings = _settings()
    framework = CapitalPromotionFramework.__new__(CapitalPromotionFramework)
    framework._settings = settings
    rec = framework.recommend(
        Decimal("5000"),
        regime=_regime(),
        drawdown=_drawdown("0"),
        months_profitable=12,
    )
    assert rec.auto_increase is False

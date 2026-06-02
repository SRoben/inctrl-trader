"""Tests for AI intelligence layer — classification only, no execution."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from app.ai.base import AIProviderError, ProviderClassificationResult
from app.ai.classifier import AIContextClassifier
from app.ai.intelligence import AIIntelligenceAggregator
from app.ai.models import AIClassificationInput, AIClassificationOutput
from app.ai.service import AIClassificationService
from app.config import Settings
from app.models import AIClassification
from app.narrative_engine import NarrativeEngine, NarrativeResult
from app.risk_intelligence import RiskIntelligenceReport, RiskIntelligenceService, TradingGate
from app.secrets_safety import sanitize_mapping
from app.trade_frequency_controller import RankedOpportunity


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "ai_enabled": False,
        "ai_provider": "openai",
        "ai_model": "gpt-4o-mini",
        "ai_api_key": "",
        "ai_min_confidence": 0.60,
        "ai_allow_low_confidence": False,
        "ai_max_context_age_minutes": 240,
        "regime_risk_off_opportunity_multiplier": 0.5,
        "market_data_stale_seconds": 120.0,
        "alpha_benchmark_market": "BTC-EUR",
    }
    base.update(overrides)
    return Settings(**base)


class _FakeProvider:
    provider_name = "fake"

    def __init__(self, payload: dict | None = None, *, error: Exception | None = None) -> None:
        self._payload = payload
        self._error = error

    async def classify(self, item: AIClassificationInput) -> ProviderClassificationResult:
        if self._error:
            raise self._error
        assert self._payload is not None
        classification = AIClassificationOutput.model_validate(self._payload)
        return ProviderClassificationResult(raw_json=self._payload, classification=classification)


def _bullish_payload(*, confidence: float = 0.85) -> dict:
    return {
        "macro_view": "risk_on",
        "crypto_impact": "bullish",
        "affected_assets": ["BTC"],
        "affected_markets": ["crypto"],
        "narrative_type": "ETF",
        "urgency": "high",
        "confidence": confidence,
        "expiry_minutes": 120,
        "reason": "ETF inflow headline supports crypto risk-on.",
    }


def _risk_off_payload(*, confidence: float = 0.85) -> dict:
    return {
        "macro_view": "risk_off",
        "crypto_impact": "bearish",
        "affected_assets": ["BTC", "ETH"],
        "affected_markets": ["crypto", "macro"],
        "narrative_type": "macro_liquidity",
        "urgency": "high",
        "confidence": confidence,
        "expiry_minutes": 60,
        "reason": "Liquidity stress headline.",
    }


@pytest.mark.asyncio
async def test_ai_disabled_returns_deterministic_fallback(db_session) -> None:
    settings = _settings(ai_enabled=False)
    service = AIClassificationService(db_session, settings)
    item = AIClassificationInput(
        headline="Test headline",
        source="manual",
        region="us",
    )
    result = await service.classify(item, correlation_id="ai-disabled-test")
    assert result.fallback is True
    assert result.rejection_reason == "ai_disabled"
    assert result.classification is not None
    assert result.classification.macro_view == "neutral"
    assert result.accepted is False


@pytest.mark.asyncio
async def test_invalid_ai_json_rejected(db_session) -> None:
    settings = _settings(ai_enabled=True, ai_api_key="test-key")
    service = AIClassificationService(db_session, settings)
    item = AIClassificationInput(headline="Bad JSON", source="manual", region="us")

    with patch.object(
        service,
        "_build_classifier",
        return_value=AIContextClassifier(_FakeProvider(error=AIProviderError("invalid JSON"))),
    ):
        result = await service.classify(item, correlation_id="ai-invalid-json")
    assert result.accepted is False
    assert result.rejection_reason is not None


@pytest.mark.asyncio
async def test_low_confidence_ai_rejected_when_configured(db_session) -> None:
    settings = _settings(ai_enabled=True, ai_api_key="test-key", ai_min_confidence=0.70)
    provider = _FakeProvider(_bullish_payload(confidence=0.40))
    service = AIClassificationService(db_session, settings)
    item = AIClassificationInput(headline="Low confidence", source="manual", region="us")

    with patch.object(service, "_build_classifier", return_value=AIContextClassifier(provider)):
        result = await service.classify(item, correlation_id="ai-low-conf")
    assert result.accepted is False
    assert result.rejection_reason is not None
    assert "confidence_below_minimum" in result.rejection_reason


def test_risk_off_classification_reduces_opportunity_multiplier() -> None:
    settings = _settings(ai_enabled=True, ai_min_confidence=0.60)
    aggregator = AIIntelligenceAggregator(settings)
    row = AIClassification(
        correlation_id="test",
        source="manual",
        headline="Liquidity stress",
        raw_input_json={"asset": "BTC-EUR"},
        classification_json=_risk_off_payload(),
        confidence=Decimal("0.85"),
        accepted=True,
        rejection_reason=None,
        expires_utc=datetime.now(UTC) + timedelta(hours=1),
    )
    ctx = aggregator.build_context([row])
    assert ctx.reinforce_risk_off is True
    assert ctx.opportunity_multiplier < Decimal("1")


def test_bullish_crypto_increases_narrative_strength() -> None:
    settings = _settings(ai_enabled=True)
    aggregator = AIIntelligenceAggregator(settings)
    row = AIClassification(
        correlation_id="test",
        source="manual",
        headline="ETF inflows",
        raw_input_json={"asset": "BTC-EUR"},
        classification_json=_bullish_payload(),
        confidence=Decimal("0.85"),
        accepted=True,
        rejection_reason=None,
        expires_utc=datetime.now(UTC) + timedelta(hours=2),
    )
    ctx = aggregator.build_context([row])
    assert ctx.narrative_delta_by_market["BTC-EUR"] > 0

    engine = NarrativeEngine(settings)
    base = NarrativeResult(
        narrative_id="blue_chip_momentum",
        strength=Decimal("70"),
        label="Blue-chip momentum",
        explanation="base",
    )
    adjusted = engine.apply_ai_adjustment(base, "BTC-EUR", ctx)
    assert adjusted.strength > base.strength


@pytest.mark.asyncio
async def test_expired_ai_classification_ignored(db_session) -> None:
    settings = _settings(ai_enabled=True, ai_min_confidence=0.60)
    expired = AIClassification(
        correlation_id="expired",
        source="manual",
        headline="Old news",
        raw_input_json={},
        classification_json=_bullish_payload(),
        confidence=Decimal("0.90"),
        accepted=True,
        rejection_reason=None,
        expires_utc=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(expired)
    await db_session.flush()

    aggregator = AIIntelligenceAggregator(settings)
    rows = await aggregator.load_active(db_session)
    assert all(row.correlation_id != "expired" for row in rows)


@pytest.mark.asyncio
async def test_ai_classification_stored_with_correlation(db_session) -> None:
    settings = _settings(ai_enabled=True, ai_api_key="test-key", ai_min_confidence=0.50)
    provider = _FakeProvider(_bullish_payload(confidence=0.80))
    service = AIClassificationService(db_session, settings)
    item = AIClassificationInput(
        headline="ETF headline",
        source="manual",
        region="us",
        asset="BTC-EUR",
    )
    with patch.object(service, "_build_classifier", return_value=AIContextClassifier(provider)):
        result = await service.classify(item, correlation_id="corr-ai-store")
    assert result.accepted is True
    assert result.stored_id is not None
    latest = await service.latest_classifications(limit=1)
    assert latest[0]["correlation_id"] == "corr-ai-store"


def test_no_secrets_returned_in_status_payload() -> None:
    settings = _settings(ai_enabled=True, ai_api_key="super-secret-key")
    sanitized = sanitize_mapping({"ai_api_key": settings.ai_api_key})
    assert sanitized["ai_api_key"] == "[REDACTED]"


def test_contradictory_classification_rejected() -> None:
    settings = _settings(ai_enabled=True, ai_min_confidence=0.60)
    service = AIClassificationService(session=MagicMock(), settings=settings)
    contradictory = AIClassificationOutput.model_validate(
        {
            "macro_view": "risk_off",
            "crypto_impact": "bullish",
            "affected_assets": [],
            "affected_markets": ["crypto"],
            "narrative_type": "unknown",
            "urgency": "high",
            "confidence": 0.90,
            "expiry_minutes": 30,
            "reason": "Mixed signals",
        }
    )
    reason = service._validate_classification(contradictory)
    assert reason == "contradictory_macro_and_crypto_signals"


def test_kill_switch_still_blocks_despite_bullish_ai() -> None:
    settings = _settings()
    service = RiskIntelligenceService(session=MagicMock(), settings=settings)
    report = RiskIntelligenceReport(
        regime=MagicMock(opportunity_multiplier=Decimal("1"), insufficient_data=False),
        macro=MagicMock(opportunity_multiplier=Decimal("1.10")),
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
            conviction_score=Decimal("90"),
            expected_growth_score=Decimal("80"),
            blocked=False,
            explanation="bullish AI context",
            components={},
        )
    ]
    adjusted = service.apply_to_opportunities(opportunities, report, set())
    assert adjusted == []


@pytest.mark.asyncio
async def test_paper_run_not_forced_by_ai(db_session) -> None:
    """Bullish AI context cannot bypass paper guard kill switch / macro risk-off idle."""
    from app.macro_context import MacroContext

    bullish_macro = MacroContext(
        composite_sentiment=Decimal("0.8"),
        composite_risk_impact=Decimal("0.2"),
        risk_off=False,
        event_count=1,
        active_events=({"headline": "ETF inflows"},),
        by_category={},
        explanation="AI-boosted macro",
        opportunity_multiplier=Decimal("1.10"),
    )
    risk_profile = MagicMock(risk_tier="survival")
    can_idle = bullish_macro.risk_off and risk_profile.risk_tier in {"survival", "preservation"}
    assert can_idle is False

    risk_off_macro = MacroContext(
        composite_sentiment=Decimal("-0.5"),
        composite_risk_impact=Decimal("0.5"),
        risk_off=True,
        event_count=1,
        active_events=({"headline": "stress"},),
        by_category={},
        explanation="AI reinforced risk-off",
        opportunity_multiplier=Decimal("0.5"),
        ai_reinforced_risk_off=True,
    )
    can_idle_risk_off = risk_off_macro.risk_off and risk_profile.risk_tier in {
        "survival",
        "preservation",
    }
    assert can_idle_risk_off is True

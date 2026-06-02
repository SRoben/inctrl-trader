from datetime import UTC, datetime
from decimal import Decimal

from app.config import Settings
from app.data_quality import analyze_data_quality, validate_snapshot
from app.market_volume import volume_24h_eur
from app.models import MarketSnapshot
from app.opportunity_diagnostics import OpportunityFunnel, diagnose_no_opportunities


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "asset_whitelist": "BTC-EUR,ETH-EUR,SOL-EUR",
        "alpha_tier_1_markets": "BTC-EUR,ETH-EUR",
        "data_quality_min_volume_24h_eur": 5000.0,
        "data_quality_volume_tier1_min_eur": 50000.0,
        "data_quality_abnormal_volume_blocks": False,
        "data_quality_require_btc_for_global_regime": True,
        "data_quality_require_eth_for_global_regime": False,
    }
    base.update(overrides)
    return Settings(**base)


def _snapshot(
    market: str = "BTC-EUR",
    *,
    volume_base: str = "50",
    volume_quote: str | None = None,
    last: str = "90000",
) -> MarketSnapshot:
    raw: dict = {}
    if volume_quote:
        raw["volumeQuote"] = volume_quote
    return MarketSnapshot(
        market=market,
        bid=Decimal(last) - Decimal("10"),
        ask=Decimal(last),
        last=Decimal(last),
        spread_bps=Decimal("10"),
        volume_24h=Decimal(volume_base),
        source="test",
        fetched_utc=datetime.now(UTC),
        raw_json=raw,
    )


def test_volume_quote_used_when_present() -> None:
    snap = _snapshot(volume_base="50", volume_quote="4500000")
    assert volume_24h_eur(snap) == Decimal("4500000")


def test_legacy_base_volume_converted_via_last() -> None:
    snap = _snapshot(volume_base="50", last="90000")
    assert volume_24h_eur(snap) == Decimal("4500000")


def test_btc_base_volume_no_longer_false_abnormal() -> None:
    settings = _settings()
    snap = _snapshot("BTC-EUR", volume_base="50", last="90000")
    result = validate_snapshot(snap, settings)
    assert result.severity != "block"
    assert "abnormal_volume" not in result.reasons


def test_adaptive_tier_thresholds() -> None:
    settings = _settings()
    snapshots = {
        "BTC-EUR": _snapshot("BTC-EUR", volume_quote="5000000", last="90000"),
        "ETH-EUR": _snapshot("ETH-EUR", volume_quote="2000000", last="3000"),
        "SOL-EUR": _snapshot("SOL-EUR", volume_quote="100000", last="150"),
    }
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert "BTC-EUR" in assessment.tradable_markets
    assert len(assessment.adaptive_thresholds) == 3


def test_diagnose_weak_conviction() -> None:
    funnel = OpportunityFunnel(universe_count=3, evaluated=3, weak_conviction=3)
    diagnosis = diagnose_no_opportunities(
        funnel=funnel,
        global_dq_ok=True,
        global_dq_reason=None,
        trading_gate_can_trade=True,
        trading_gate_reason="ok",
        min_conviction=65.0,
        top_conviction=Decimal("42"),
        top_growth=Decimal("35"),
    )
    assert diagnosis.has_opportunities is False
    assert diagnosis.primary_reason == "insufficient_conviction"


def test_diagnose_global_data_quality() -> None:
    funnel = OpportunityFunnel(universe_count=5, data_quality_blocked=2)
    diagnosis = diagnose_no_opportunities(
        funnel=funnel,
        global_dq_ok=False,
        global_dq_reason="benchmark_btc_invalid",
        trading_gate_can_trade=False,
        trading_gate_reason="stale_market_data",
        min_conviction=65.0,
    )
    assert diagnosis.has_opportunities is False

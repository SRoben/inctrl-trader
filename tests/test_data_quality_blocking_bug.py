"""Regression tests for global data quality blocking all markets."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.config import Settings
from app.data_quality import DataQualityService, analyze_data_quality, validate_snapshot
from app.data_quality_rules import evaluate_market_rules
from app.models import HistoricalCandle, MarketSnapshot


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "asset_whitelist": (
            "BTC-EUR,ETH-EUR,SOL-EUR,XRP-EUR,ADA-EUR,DOGE-EUR,AVAX-EUR,DOT-EUR,LINK-EUR"
        ),
        "alpha_tier_1_markets": "BTC-EUR,ETH-EUR",
        "market_data_stale_seconds": 120.0,
        "max_spread_bps": 50.0,
        "data_quality_min_volume_24h_eur": 5000.0,
        "data_quality_volume_tier1_min_eur": 50000.0,
        "data_quality_volume_tier2_min_eur": 25000.0,
        "data_quality_volume_tier3_min_eur": 10000.0,
        "data_quality_adaptive_spread_enabled": True,
        "data_quality_spread_tier1_bps": 30.0,
        "data_quality_spread_tier2_bps": 40.0,
        "data_quality_global_failure_threshold_percent": 0.50,
        "data_quality_abnormal_volume_blocks": False,
        "data_quality_require_btc_for_global_regime": True,
        "data_quality_require_eth_for_global_regime": True,
        "alpha_benchmark_market": "BTC-EUR",
    }
    base.update(overrides)
    return Settings(**base)


def _healthy_snapshot(
    market: str,
    *,
    volume_quote: str,
    last: str,
    spread: str = "8",
) -> MarketSnapshot:
    last_dec = Decimal(last)
    spread_bps = Decimal(spread)
    half_spread = last_dec * spread_bps / Decimal("20000")
    if half_spread <= 0 or last_dec - half_spread <= 0:
        bid = last_dec * Decimal("0.9995")
        ask = last_dec * Decimal("1.0005")
    else:
        bid = last_dec - half_spread
        ask = last_dec + half_spread
    return MarketSnapshot(
        market=market,
        bid=bid,
        ask=ask,
        last=last_dec,
        spread_bps=spread_bps,
        volume_24h=Decimal(volume_quote),
        source="test",
        fetched_utc=datetime.now(UTC),
        raw_json={"volumeQuote": volume_quote, "volume_stored_as_quote": "true"},
    )


def _full_healthy_universe() -> dict[str, MarketSnapshot]:
    return {
        "BTC-EUR": _healthy_snapshot("BTC-EUR", volume_quote="6500000", last="90000"),
        "ETH-EUR": _healthy_snapshot("ETH-EUR", volume_quote="4200000", last="3000"),
        "SOL-EUR": _healthy_snapshot("SOL-EUR", volume_quote="3100000", last="150"),
        "XRP-EUR": _healthy_snapshot("XRP-EUR", volume_quote="3200000", last="0.55"),
        "ADA-EUR": _healthy_snapshot("ADA-EUR", volume_quote="800000", last="0.45"),
        "DOGE-EUR": _healthy_snapshot("DOGE-EUR", volume_quote="900000", last="0.12"),
        "AVAX-EUR": _healthy_snapshot("AVAX-EUR", volume_quote="700000", last="35"),
        "DOT-EUR": _healthy_snapshot("DOT-EUR", volume_quote="600000", last="6"),
        "LINK-EUR": _healthy_snapshot("LINK-EUR", volume_quote="500000", last="14"),
    }


def test_healthy_btc_passes() -> None:
    settings = _settings()
    snapshots = _full_healthy_universe()
    result = validate_snapshot(snapshots["BTC-EUR"], settings)
    assert result.ok is True
    assert result.severity == "ok"


def test_healthy_eth_passes() -> None:
    settings = _settings()
    snapshots = _full_healthy_universe()
    result = validate_snapshot(snapshots["ETH-EUR"], settings)
    assert result.ok is True


def test_full_universe_not_globally_blocked() -> None:
    settings = _settings()
    assessment = analyze_data_quality(_full_healthy_universe(), settings)
    assert assessment.global_ok is True
    assert assessment.global_block_reason is None
    assert len(assessment.tradable_markets) == 9
    assert assessment.blocking_markets == ()


def test_abnormal_spread_blocks_market_only() -> None:
    settings = _settings()
    snapshots = _full_healthy_universe()
    snapshots["SOL-EUR"] = _healthy_snapshot(
        "SOL-EUR", volume_quote="3100000", last="150", spread="75"
    )
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert "SOL-EUR" in assessment.blocking_markets
    assert "BTC-EUR" in assessment.tradable_markets
    sol_status = next(s for s in assessment.per_market_status if s.market == "SOL-EUR")
    assert sol_status.failed_rule == "spread_bps"
    assert sol_status.explanation == "Spread exceeds threshold."


def test_abnormal_volume_blocks_when_configured() -> None:
    settings = _settings(data_quality_abnormal_volume_blocks=True)
    snapshots = _full_healthy_universe()
    snapshots["DOGE-EUR"] = _healthy_snapshot(
        "DOGE-EUR", volume_quote="100", last="0.12"
    )
    assessment = analyze_data_quality(snapshots, settings)
    assert "DOGE-EUR" in assessment.blocking_markets
    doge = next(s for s in assessment.per_market_status if s.market == "DOGE-EUR")
    assert doge.failed_rule == "volume_24h_eur"


def test_one_bad_market_does_not_trigger_global_failure() -> None:
    settings = _settings()
    snapshots = _full_healthy_universe()
    snapshots["LINK-EUR"] = _healthy_snapshot(
        "LINK-EUR", volume_quote="500000", last="14", spread="90"
    )
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is True
    assert assessment.global_block_reason is None
    assert assessment.failure_ratio < 0.50
    assert len(assessment.tradable_markets) == 8


def test_global_failure_only_when_threshold_exceeded() -> None:
    settings = _settings(
        data_quality_require_btc_for_global_regime=False,
        data_quality_require_eth_for_global_regime=False,
        max_spread_bps=20.0,
        data_quality_adaptive_spread_enabled=False,
    )
    snapshots = _full_healthy_universe()
    for market in ("BTC-EUR", "ETH-EUR", "SOL-EUR", "XRP-EUR", "ADA-EUR"):
        last = snapshots[market].last
        snapshots[market] = _healthy_snapshot(
            market,
            volume_quote=str(snapshots[market].volume_24h),
            last=str(last),
            spread="80",
        )
    assessment = analyze_data_quality(snapshots, settings)
    assert assessment.global_ok is False
    assert assessment.global_block_reason == "too_many_market_failures"
    assert assessment.failure_ratio >= 0.50


def test_stale_candle_does_not_block_when_candle_is_old() -> None:
    settings = _settings()
    snapshot = _healthy_snapshot("BTC-EUR", volume_quote="6500000", last="90000")
    stale_candle = HistoricalCandle(
        exchange="bitvavo",
        market="BTC-EUR",
        timeframe="1h",
        candle_start_utc=datetime.now(UTC) - timedelta(hours=48),
        collected_utc=datetime.now(UTC) - timedelta(hours=48),
        open=Decimal("50000"),
        high=Decimal("51000"),
        low=Decimal("49000"),
        close=Decimal("50500"),
        volume=Decimal("100"),
    )
    report = evaluate_market_rules(
        snapshot,
        settings,
        latest_candle=stale_candle,
    )
    assert report.tradable is True
    conflict = next(r for r in report.all_rules if r.rule == "ticker_candle_conflict")
    assert conflict.passed is True


def test_quote_eur_volume_without_double_conversion() -> None:
    settings = _settings()
    snapshot = MarketSnapshot(
        market="BTC-EUR",
        bid=Decimal("89900"),
        ask=Decimal("90100"),
        last=Decimal("90000"),
        spread_bps=Decimal("5"),
        volume_24h=Decimal("6500000"),
        source="test",
        fetched_utc=datetime.now(UTC),
        raw_json={"volume_stored_as_quote": "true"},
    )
    assessment = analyze_data_quality(
        {"BTC-EUR": snapshot},
        settings,
        whitelist_markets=["BTC-EUR"],
    )
    btc = assessment.per_market_status[0]
    assert btc.tradable is True
    assert btc.failed_rule is None


def test_build_debug_returns_all_rules() -> None:
    settings = _settings()
    service = DataQualityService(settings)
    debug = service.build_debug(_full_healthy_universe())
    assert debug["global_ok"] is True
    assert len(debug["markets"]) == 9
    btc = next(m for m in debug["markets"] if m["market"] == "BTC-EUR")
    rule_names = {r["rule"] for r in btc["rules"]}
    assert "spread_bps" in rule_names
    assert "volume_24h_eur" in rule_names
    assert all("passed" in r for r in btc["rules"])

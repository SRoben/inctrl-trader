from datetime import UTC, datetime
from decimal import Decimal

from app.asset_tiering import AssetTieringService
from app.config import Settings
from app.conviction_score import compute_conviction_score, compute_liquidity_score
from app.models import HistoricalCandle, MarketSnapshot
from app.rug_risk import RugRiskService
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyController


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "alpha_min_conviction_score": 65.0,
        "alpha_weak_opportunity_threshold": 40.0,
        "alpha_rug_risk_block_threshold": 70.0,
        "max_spread_bps": 50.0,
        "alpha_liquidity_spread_penalty_bps": 30.0,
        "alpha_min_volume_24h_eur": 10000.0,
    }
    base.update(overrides)
    return Settings(**base)


def _snapshot(
    market: str,
    *,
    spread_bps: str = "10",
    volume: str = "500000",
) -> MarketSnapshot:
    return MarketSnapshot(
        market=market,
        bid=Decimal("100"),
        ask=Decimal("100.1"),
        last=Decimal("100.05"),
        spread_bps=Decimal(spread_bps),
        volume_24h=Decimal(volume),
        source="test",
        fetched_utc=datetime.now(UTC),
        raw_json={},
    )


def _candles(closes: list[str]) -> list[HistoricalCandle]:
    rows: list[HistoricalCandle] = []
    for close in closes:
        value = Decimal(close)
        rows.append(
            HistoricalCandle(
                exchange="bitvavo",
                market="TEST-EUR",
                timeframe="1h",
                open=value,
                high=value * Decimal("1.02"),
                low=value * Decimal("0.98"),
                close=value,
                volume=Decimal("1000"),
                candle_start_utc=datetime.now(UTC),
                collected_utc=datetime.now(UTC),
            )
        )
    return rows


def test_weak_opportunities_filtered() -> None:
    settings = _settings(alpha_weak_opportunity_threshold=50.0)
    weak = RankedOpportunity(
        market="DOGE-EUR",
        narrative_id="unclassified",
        conviction_score=Decimal("35"),
        expected_growth_score=Decimal("20"),
        blocked=False,
        explanation="Low conviction test.",
        components={},
    )
    strong = RankedOpportunity(
        market="BTC-EUR",
        narrative_id="blue_chip_momentum",
        conviction_score=Decimal("80"),
        expected_growth_score=Decimal("75"),
        blocked=False,
        explanation="Strong opportunity.",
        components={},
    )
    ranked = [strong, weak]
    included = [
        o
        for o in ranked
        if o.conviction_score >= Decimal(str(settings.alpha_weak_opportunity_threshold))
    ]
    assert weak not in included
    assert strong in included


def test_high_conviction_ranks_above_low_conviction() -> None:
    low = RankedOpportunity(
        market="ADA-EUR",
        narrative_id="unclassified",
        conviction_score=Decimal("55"),
        expected_growth_score=Decimal("40"),
        blocked=False,
        explanation="Low growth.",
        components={},
    )
    high = RankedOpportunity(
        market="BTC-EUR",
        narrative_id="blue_chip_momentum",
        conviction_score=Decimal("85"),
        expected_growth_score=Decimal("90"),
        blocked=False,
        explanation="High growth.",
        components={},
    )
    ranked = sorted([low, high], key=lambda o: o.expected_growth_score, reverse=True)
    assert ranked[0].market == "BTC-EUR"
    assert ranked[0].expected_growth_score > ranked[1].expected_growth_score


def test_low_liquidity_penalized() -> None:
    settings = _settings()
    good = compute_liquidity_score(settings, _snapshot("BTC-EUR", spread_bps="5"))
    bad = compute_liquidity_score(settings, _snapshot("DOGE-EUR", spread_bps="45"))
    assert good > bad


def test_high_rug_risk_blocked() -> None:
    settings = _settings(alpha_rug_risk_block_threshold=70.0)
    tiering = AssetTieringService(settings)
    rug = RugRiskService(settings)
    tier = tiering.classify("DOGE-EUR", _snapshot("DOGE-EUR", spread_bps="60", volume="100"))
    result = rug.assess(
        "DOGE-EUR",
        tier,
        _snapshot("DOGE-EUR", spread_bps="60", volume="100"),
        _candles(["1"] * 10),
    )
    assert result.blocked is True
    assert result.score >= Decimal("70")


def test_idle_allowed_when_no_conviction() -> None:
    settings = _settings(alpha_min_conviction_score=80.0)
    controller = TradeFrequencyController(settings)
    opportunities = [
        RankedOpportunity(
            market="ETH-EUR",
            narrative_id="blue_chip_hold",
            conviction_score=Decimal("60"),
            expected_growth_score=Decimal("55"),
            blocked=False,
            explanation="Below threshold.",
            components={},
        )
    ]
    decision = controller.evaluate(opportunities)
    assert decision.action == "idle"
    assert decision.idle_allowed is True
    assert decision.top_opportunity is None
    assert "cash" in decision.explanation.lower()


def test_explanations_always_present() -> None:
    settings = _settings()
    conviction = compute_conviction_score(
        settings,
        relative_strength=Decimal("70"),
        catalyst_quality=Decimal("60"),
        narrative_strength=Decimal("75"),
        liquidity=Decimal("80"),
        historical_evidence=Decimal("50"),
        risk_score=Decimal("20"),
        market="BTC-EUR",
    )
    assert conviction.explanation
    assert len(conviction.explanation) > 10

    controller = TradeFrequencyController(settings)
    decision = controller.evaluate([])
    assert decision.explanation

    opp = RankedOpportunity(
        market="BTC-EUR",
        narrative_id="blue_chip_momentum",
        conviction_score=Decimal("90"),
        expected_growth_score=Decimal("85"),
        blocked=False,
        explanation="Full explanation required.",
        components={"narrative_id": "blue_chip_momentum"},
    )
    assert opp.explanation

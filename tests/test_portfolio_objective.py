from decimal import Decimal

from app.config import Settings
from app.portfolio_objective import OBJECTIVE, objective_to_dict
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyController


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "alpha_min_conviction_score": 65.0,
    }
    base.update(overrides)
    return Settings(**base)


def _opp(market: str, conviction: str, growth: str) -> RankedOpportunity:
    return RankedOpportunity(
        market=market,
        narrative_id="test",
        conviction_score=Decimal(conviction),
        expected_growth_score=Decimal(growth),
        blocked=False,
        explanation="test",
        components={"narrative_id": "test"},
    )


def test_objective_documents_growth_not_activity() -> None:
    body = objective_to_dict()
    assert body["primary"] == "maximize_expected_portfolio_value_growth"
    assert "win_rate" in body["do_not_optimize_for"]
    assert "trade_count" in body["do_not_optimize_for"]
    assert "expected_growth" in body["optimize_for"]
    assert "zero_trades" in body["valid_outcomes"]
    assert any("Cash is a valid" in p for p in body["principles"])


def test_trade_frequency_prefers_idle_over_mediocre() -> None:
    settings = _settings()
    controller = TradeFrequencyController(settings)
    decision = controller.evaluate([_opp("BTC-EUR", "40", "30")])
    assert decision.action == "idle"
    assert decision.idle_allowed is True


def test_trade_frequency_selects_single_top_by_growth() -> None:
    settings = _settings()
    controller = TradeFrequencyController(settings)
    decision = controller.evaluate(
        [
            _opp("BTC-EUR", "80", "70"),
            _opp("ETH-EUR", "75", "85"),
            _opp("SOL-EUR", "66", "60"),
        ]
    )
    assert decision.action == "consider_entry"
    assert decision.top_opportunity is not None
    assert decision.top_opportunity.market == "ETH-EUR"
    assert "one strong trade" in decision.explanation.lower() or "single" in decision.explanation.lower()


def test_objective_principles_match_product_intent() -> None:
    assert "Cash is a valid allocation." in OBJECTIVE.principles
    assert "Zero trades is a valid outcome." in OBJECTIVE.principles

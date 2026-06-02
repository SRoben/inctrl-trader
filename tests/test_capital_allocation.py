from decimal import Decimal

from app.allocation_planner import AllocationPlanner
from app.config import Settings
from app.financial_independence_planner import FinancialIndependencePlanner
from app.idle_allocator import IdleAllocator
from app.opportunity_allocator import OpportunityAllocator
from app.portfolio_growth_optimizer import PortfolioGrowthOptimizer
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyDecision


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "allocation_min_growth_score": 40.0,
        "alpha_min_conviction_score": 65.0,
        "allocation_top_opportunity_boost": 1.5,
        "max_position_size_eur": 1000.0,
        "position_sizing_max_single_pct": 0.50,
        "allocation_max_deploy_pct": 0.85,
        "fi_target_annual_net_income_eur": 24000.0,
        "fi_safe_withdrawal_rate": 0.04,
        "fi_expected_return_min": 0.08,
        "fi_expected_return_max": 0.15,
        "idle_cash_min_pct": 0.50,
        "idle_defensive_allocation_pct": 0.30,
    }
    base.update(overrides)
    return Settings(**base)


def _opp(
    market: str,
    *,
    growth: str,
    conviction: str = "75",
    blocked: bool = False,
) -> RankedOpportunity:
    return RankedOpportunity(
        market=market,
        narrative_id="test",
        conviction_score=Decimal(conviction),
        expected_growth_score=Decimal(growth),
        blocked=blocked,
        explanation="test",
        components={},
    )


def test_best_opportunity_gets_larger_allocation() -> None:
    settings = _settings()
    allocator = OpportunityAllocator(settings)
    opps = [
        _opp("BTC-EUR", growth="90"),
        _opp("ETH-EUR", growth="60"),
        _opp("SOL-EUR", growth="50"),
    ]
    result = allocator.allocate(
        opps,
        total_capital=Decimal("1000"),
        deployable_eur=Decimal("850"),
    )
    assert len(result.allocations) >= 2
    btc = next(a for a in result.allocations if a.market == "BTC-EUR")
    sol = next(a for a in result.allocations if a.market == "SOL-EUR")
    assert btc.allocation_eur > sol.allocation_eur


def test_weak_opportunities_receive_none() -> None:
    settings = _settings(allocation_min_growth_score=50.0)
    allocator = OpportunityAllocator(settings)
    opps = [
        _opp("DOGE-EUR", growth="30", conviction="70"),
        _opp("ADA-EUR", growth="35", conviction="72"),
    ]
    result = allocator.allocate(
        opps,
        total_capital=Decimal("1000"),
        deployable_eur=Decimal("850"),
    )
    assert result.allocations == ()
    assert result.deployable_eur == Decimal("0")


def test_idle_allocation_works() -> None:
    settings = _settings()
    idle = IdleAllocator(settings)
    result = idle.allocate(total_capital=Decimal("1000"))
    assert result.mode == "idle"
    assert result.cash_eur >= Decimal("500")
    cash = next(a for a in result.allocations if a.asset_class == "cash")
    assert cash.allocation_eur > 0
    defensive = [a for a in result.allocations if a.asset_class == "defensive"]
    assert len(defensive) >= 1


def test_fi_progress_calculated() -> None:
    settings = _settings(fi_target_annual_net_income_eur=24000.0, fi_safe_withdrawal_rate=0.04)
    planner = FinancialIndependencePlanner(settings)
    status = planner.evaluate(
        current_capital=Decimal("300000"),
        portfolio_growth_score=Decimal("70"),
    )
    assert status.required_capital_eur == Decimal("600000")
    assert status.progress_pct == Decimal("50")
    assert status.timeline.years_at_return_mid is not None


def test_expected_growth_score_used_in_optimizer() -> None:
    settings = _settings()
    optimizer = PortfolioGrowthOptimizer(settings)
    opps = [
        _opp("BTC-EUR", growth="85"),
        _opp("ETH-EUR", growth="55"),
    ]
    result = optimizer.optimize(opps)
    assert result.portfolio_growth_score > Decimal("0")
    assert result.weights[0].market == "BTC-EUR"
    assert result.weights[0].weight > result.weights[1].weight


def test_allocation_planner_uses_idle_when_no_actionable() -> None:
    settings = _settings()
    planner = AllocationPlanner(settings)
    frequency = TradeFrequencyDecision(
        action="idle",
        top_opportunity=None,
        actionable_count=0,
        explanation="No conviction.",
        idle_allowed=True,
    )
    plan = planner.plan(
        [],
        total_capital=Decimal("1000"),
        frequency=frequency,
    )
    assert plan.mode == "idle"
    assert len(plan.idle_allocations) > 0

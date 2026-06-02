from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.allocation_planner import AllocationPlanner
from app.capital_rotation import CapitalRotationEngine
from app.config import Settings
from app.expected_growth_engine import ExpectedGrowthEngine
from app.financial_independence_planner import FinancialIndependencePlanner
from app.market_data import get_latest_snapshots
from app.opportunity_ranking import OpportunityRankingEngine
from app.portfolio import get_portfolio_state
from app.portfolio_growth_optimizer import PortfolioGrowthOptimizer
from app.portfolio_objective import objective_to_dict
from app.risk_intelligence import RiskIntelligenceService
from app.trade_frequency_controller import TradeFrequencyController


class CapitalAllocationService:
    """Orchestrate capital allocation and financial independence planning."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._ranking = OpportunityRankingEngine(session, settings)
        self._risk = RiskIntelligenceService(session, settings)
        self._planner = AllocationPlanner(settings)
        self._optimizer = PortfolioGrowthOptimizer(settings)
        self._growth_engine = ExpectedGrowthEngine(settings)
        self._fi = FinancialIndependencePlanner(settings)
        self._rotation = CapitalRotationEngine()
        self._frequency = TradeFrequencyController(settings)

    async def build_allocation(self) -> dict:
        rank_result = await self._ranking.rank_opportunities(persist=False)
        report = await self._risk.build_report()
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

        opportunities = self._parse_opportunities(rank_result["ranked"])
        frequency = self._frequency.evaluate(opportunities)
        risk_scale = report.risk_profile.position_scale

        plan = self._planner.plan(
            opportunities,
            total_capital=portfolio.total_value_eur,
            frequency=frequency,
            risk_scale=risk_scale,
        )

        current_holdings: dict[str, Decimal] = {}
        for market, position in portfolio.positions.items():
            mark = mark_prices.get(market, position.avg_price_eur)
            current_holdings[market] = position.quantity * mark

        growth_scores = {o.market: o.expected_growth_score for o in opportunities}
        rotation = self._rotation.recommend(
            current_holdings=current_holdings,
            target_allocations=plan.opportunity_allocations,
            growth_scores=growth_scores,
        )

        return {
            "mode": plan.mode,
            "total_capital_eur": str(plan.total_capital),
            "deployable_eur": str(plan.deployable_eur),
            "cash_eur": str(plan.cash_eur),
            "opportunity_allocations": [
                self._market_allocation_dict(item) for item in plan.opportunity_allocations
            ],
            "idle_allocations": [
                self._idle_allocation_dict(item) for item in plan.idle_allocations
            ],
            "rotation": {
                "actions": [
                    {
                        "action": action.action,
                        "market": action.market,
                        "amount_eur": str(action.amount_eur),
                        "reason": action.reason,
                    }
                    for action in rotation.actions
                ],
                "explanation": rotation.explanation,
            },
            "trade_frequency": rank_result["trade_frequency"],
            "risk_profile_tier": report.risk_profile.tier,
            "explanation": plan.explanation,
        }

    async def build_growth_profile(self) -> dict:
        rank_result = await self._ranking.rank_opportunities(persist=False)
        opportunities = self._parse_opportunities(rank_result["ranked"])
        optimization = self._optimizer.optimize(opportunities)

        weight_map = {w.market: w.weight for w in optimization.weights}
        portfolio_est = self._growth_engine.portfolio_estimate(opportunities, weight_map)

        return {
            "portfolio_growth_score": str(optimization.portfolio_growth_score),
            "expected_annual_return": {
                "low": str(portfolio_est.annual_return_low),
                "mid": str(portfolio_est.annual_return_mid),
                "high": str(portfolio_est.annual_return_high),
            },
            "optimized_weights": [
                {
                    "market": w.market,
                    "weight": str(w.weight),
                    "expected_growth_score": str(w.expected_growth_score),
                }
                for w in optimization.weights
            ],
            "objective": objective_to_dict(),
            "explanation": optimization.explanation,
        }

    async def build_fi_status(self) -> dict:
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

        rank_result = await self._ranking.rank_opportunities(persist=False)
        opportunities = self._parse_opportunities(rank_result["ranked"])
        optimization = self._optimizer.optimize(opportunities)
        growth_score = optimization.portfolio_growth_score

        weight_map = {w.market: w.weight for w in optimization.weights}
        portfolio_est = self._growth_engine.portfolio_estimate(opportunities, weight_map)
        actionable = rank_result.get("generation_metrics", {}).get("actionable", 0)

        status = self._fi.evaluate(
            current_capital=portfolio.total_value_eur,
            portfolio_growth_score=growth_score,
            growth_estimate=portfolio_est,
            actionable_opportunity_count=int(actionable),
        )
        return {
            "current_capital_eur": str(status.current_capital_eur),
            "target_annual_net_income_eur": str(status.target_annual_net_income_eur),
            "required_capital_eur": str(status.required_capital_eur),
            "progress_pct": str(status.progress_pct),
            "expected_return_range": {
                "low": str(status.expected_return_low),
                "mid": str(status.expected_return_mid),
                "high": str(status.expected_return_high),
            },
            "timeline_years": {
                "at_return_low": (
                    str(status.timeline.years_at_return_low)
                    if status.timeline.years_at_return_low is not None
                    else None
                ),
                "at_return_mid": (
                    str(status.timeline.years_at_return_mid)
                    if status.timeline.years_at_return_mid is not None
                    else None
                ),
                "at_return_high": (
                    str(status.timeline.years_at_return_high)
                    if status.timeline.years_at_return_high is not None
                    else None
                ),
            },
            "portfolio_growth_score": str(status.portfolio_growth_score),
            "growth_score_source": status.growth_score_source,
            "no_opportunity_diagnosis": rank_result.get("no_opportunity_diagnosis"),
            "generation_metrics": rank_result.get("generation_metrics"),
            "explanation": status.explanation,
        }

    @staticmethod
    def _parse_opportunities(ranked: list[dict]):
        from app.trade_frequency_controller import RankedOpportunity

        return [
            RankedOpportunity(
                market=item["market"],
                narrative_id=item.get("narrative_id", item["components"].get("narrative_id", "")),
                conviction_score=Decimal(item["conviction_score"]),
                expected_growth_score=Decimal(item["expected_growth_score"]),
                blocked=item["blocked"],
                explanation=item["explanation"],
                components=item["components"],
            )
            for item in ranked
        ]

    @staticmethod
    def _market_allocation_dict(item) -> dict:
        return {
            "market": item.market,
            "allocation_eur": str(item.allocation_eur),
            "allocation_pct": str(item.allocation_pct),
            "expected_growth_score": str(item.expected_growth_score),
            "explanation": item.explanation,
        }

    @staticmethod
    def _idle_allocation_dict(item) -> dict:
        return {
            "asset_class": item.asset_class,
            "market": item.market,
            "allocation_eur": str(item.allocation_eur),
            "allocation_pct": str(item.allocation_pct),
            "explanation": item.explanation,
        }

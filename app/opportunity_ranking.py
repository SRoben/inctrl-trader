from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import AIClassificationService
from app.asset_tiering import AssetTieringService
from app.asset_universe import build_asset_universe
from app.catalyst_scoring import CatalystScoringEngine
from app.config import Settings
from app.conviction_score import compute_conviction_score, compute_liquidity_score
from app.data_quality import DataQualityService
from app.events.context import resolve_current_event_context
from app.events.intelligence import EventIntelligenceService, apply_historical_adjustments
from app.expected_growth_score import compute_expected_growth_score
from app.historical_data import fetch_stored_candles
from app.market_data import get_latest_snapshots
from app.models import AssetWeight
from app.narrative_engine import NarrativeEngine
from app.narrative_evidence_store import NarrativeEvidenceStore
from app.narrative_risk_budget import NarrativeRiskBudgetService
from app.opportunity_diagnostics import OpportunityFunnel, diagnose_no_opportunities
from app.opportunity_upgrade import OpportunityUpgradeEngine
from app.portfolio import get_portfolio_state
from app.portfolio_objective import objective_to_dict
from app.relative_strength import RelativeStrengthEngine
from app.risk_intelligence import RiskIntelligenceService
from app.rug_risk import RugRiskService
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyController


class OpportunityRankingEngine:
    """Rank opportunities by expected growth — not trade count or win rate."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._tiering = AssetTieringService(settings)
        self._relative_strength = RelativeStrengthEngine(settings)
        self._narrative = NarrativeEngine(settings)
        self._catalyst = CatalystScoringEngine(settings)
        self._rug_risk = RugRiskService(settings)
        self._budget = NarrativeRiskBudgetService(settings)
        self._frequency = TradeFrequencyController(settings)
        self._upgrade = OpportunityUpgradeEngine(settings)
        self._evidence_store = NarrativeEvidenceStore(session)
        self._data_quality = DataQualityService(settings)

    async def rank_opportunities(self, *, persist: bool = True) -> dict:
        universe = build_asset_universe(self._settings)
        snapshots = await get_latest_snapshots(self._session)
        dq = self._data_quality.analyze(snapshots)
        benchmark_candles = await fetch_stored_candles(
            self._session,
            market=self._settings.alpha_benchmark_market,
            timeframe=self._settings.alpha_timeframe,
        )
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

        narrative_exposure: dict[str, Decimal] = {}
        opportunities: list[RankedOpportunity] = []
        all_scored: list[RankedOpportunity] = []
        funnel = OpportunityFunnel(universe_count=len(universe.markets))
        dq_by_market = {status.market: status for status in dq.per_market_status}
        ai_service = AIClassificationService(self._session, self._settings)
        ai_ctx = await ai_service.build_intelligence_context()
        current_event = await resolve_current_event_context(
            self._session, self._settings, ai_ctx
        )
        event_intel_service = EventIntelligenceService(self._session, self._settings)
        market_event_intel: dict[str, dict] = {}
        top_event_intel: dict | None = None

        for market in universe.markets:
            market_dq = dq_by_market.get(market)
            if market_dq is not None and market_dq.severity == "block":
                funnel.data_quality_blocked += 1
                funnel.record(market, "data_quality_blocked")
                continue

            snapshot = snapshots.get(market)
            if snapshot is None:
                funnel.missing_snapshot += 1
                funnel.record(market, "missing_snapshot")
                continue

            funnel.evaluated += 1
            candles = await fetch_stored_candles(
                self._session,
                market=market,
                timeframe=self._settings.alpha_timeframe,
            )
            tier = self._tiering.classify(market, snapshot)
            rs = self._relative_strength.compute(market, candles, benchmark_candles)
            catalyst = self._catalyst.score(market, candles)
            narrative = self._narrative.classify(tier, rs, catalyst.score)
            narrative = self._narrative.apply_ai_adjustment(narrative, market, ai_ctx)
            rug = self._rug_risk.assess(market, tier, snapshot, candles)
            liquidity = compute_liquidity_score(self._settings, snapshot)
            historical = await self._historical_evidence_score(market)
            event_intel = await event_intel_service.analyze(current_event, asset=market)
            catalyst_score = catalyst.score
            narrative_strength = narrative.strength
            historical_evidence = historical
            catalyst_score, narrative_strength, historical_evidence, hist_note = (
                apply_historical_adjustments(
                    self._settings,
                    catalyst_score=catalyst_score,
                    narrative_strength=narrative_strength,
                    historical_evidence=historical_evidence,
                    intelligence=event_intel,
                )
            )
            conviction = compute_conviction_score(
                self._settings,
                relative_strength=rs.score,
                catalyst_quality=catalyst_score,
                narrative_strength=narrative_strength,
                liquidity=liquidity,
                historical_evidence=historical_evidence,
                risk_score=rug.score,
                market=market,
            )
            growth = compute_expected_growth_score(
                self._settings,
                self._tiering,
                market=market,
                tier=tier,
                conviction=conviction.score,
                relative_strength=rs.score,
                historical_evidence=historical,
            )
            budget = self._budget.evaluate(
                narrative.narrative_id,
                narrative_exposure,
                portfolio.total_value_eur,
            )
            blocked = rug.blocked or budget.at_limit
            weak = conviction.score < Decimal(str(self._settings.alpha_weak_opportunity_threshold))

            explanation_parts = [
                conviction.explanation,
                growth.explanation,
                rs.explanation,
                catalyst.explanation,
                narrative.explanation,
                rug.explanation,
                budget.explanation,
            ]
            if weak:
                explanation_parts.append(
                    f"Weak opportunity: conviction {conviction.score:.1f} "
                    f"below threshold {self._settings.alpha_weak_opportunity_threshold:.0f}."
                )
            if market_dq is not None and market_dq.severity == "warning":
                explanation_parts.append(
                    "Data quality warning: "
                    + ", ".join(market_dq.reasons)
                    + "."
                )
            if hist_note:
                explanation_parts.append(hist_note)
            if event_intel.samples > 0:
                explanation_parts.append(event_intel.explanation)
            explanation = " | ".join(explanation_parts)

            intel_dict = event_intel.to_dict()
            market_event_intel[market] = intel_dict
            if top_event_intel is None or event_intel.event_support_score >= Decimal(
                str(top_event_intel.get("event_support_score", "0"))
            ):
                top_event_intel = {"market": market, **intel_dict}

            components = {
                "relative_strength": str(rs.score),
                "catalyst_quality": str(catalyst_score),
                "narrative_strength": str(narrative_strength),
                "liquidity": str(liquidity),
                "historical_evidence": str(historical_evidence),
                "risk_score": str(rug.score),
                "tier": str(tier.tier),
                "narrative_id": narrative.narrative_id,
                "event_type": event_intel.event_type,
                "historical_confidence": str(event_intel.historical_confidence),
                "event_support_score": str(event_intel.event_support_score),
            }

            opp = RankedOpportunity(
                market=market,
                narrative_id=narrative.narrative_id,
                conviction_score=conviction.score,
                expected_growth_score=growth.score,
                blocked=blocked,
                explanation=explanation,
                components=components,
            )
            all_scored.append(opp)

            if blocked:
                if rug.blocked:
                    funnel.rug_risk_blocked += 1
                    funnel.record(market, "rug_risk_blocked")
                if budget.at_limit:
                    funnel.narrative_budget_blocked += 1
                    funnel.record(market, "narrative_budget_blocked")
            elif weak:
                funnel.weak_conviction += 1
                funnel.record(market, "weak_conviction")
            else:
                opportunities.append(opp)
                funnel.passed_filters += 1

            if persist:
                await self._evidence_store.store(
                    narrative_id=narrative.narrative_id,
                    market=market,
                    timeframe=self._settings.alpha_timeframe,
                    conviction_score=conviction.score,
                    expected_growth_score=growth.score,
                    relative_strength=rs.score,
                    catalyst_score=catalyst.score,
                    narrative_strength=narrative.strength,
                    liquidity_score=liquidity,
                    historical_evidence_score=historical,
                    risk_score=rug.score,
                    blocked=blocked,
                    explanation=explanation,
                    evidence_json={
                        "components": components,
                        "catalyst": {
                            "volume_spike": catalyst.volume_spike,
                            "breakout": catalyst.breakout,
                        },
                        "rug_reasons": list(rug.reasons),
                        "weak": weak,
                    },
                )

        opportunities.sort(key=lambda o: o.expected_growth_score, reverse=True)
        pre_risk_count = len(opportunities)

        risk_intel = RiskIntelligenceService(self._session, self._settings)
        report = await risk_intel.build_report()
        held_markets = set(portfolio.positions.keys())
        opportunities = risk_intel.apply_to_opportunities(opportunities, report, held_markets)
        funnel.after_risk_intel = len(opportunities)

        frequency = self._frequency.evaluate(opportunities)
        funnel.actionable = frequency.actionable_count

        best_conviction: Decimal | None = None
        best_growth: Decimal | None = None
        if all_scored:
            best = max(all_scored, key=lambda o: o.conviction_score)
            best_conviction = best.conviction_score
            best_growth = max(o.expected_growth_score for o in all_scored)

        diagnosis = diagnose_no_opportunities(
            funnel=funnel,
            global_dq_ok=dq.global_ok,
            global_dq_reason=dq.global_block_reason,
            trading_gate_can_trade=report.trading_gate.can_trade,
            trading_gate_reason=report.trading_gate.reason,
            min_conviction=self._settings.alpha_min_conviction_score,
            top_conviction=best_conviction,
            top_growth=best_growth,
        )

        current_market = next(iter(portfolio.positions.keys()), None)
        upgrade = self._upgrade.evaluate(opportunities, current_market)

        return {
            "objective": objective_to_dict(),
            "ranked": [
                self._opportunity_dict(
                    o, event_intelligence=market_event_intel.get(o.market)
                )
                for o in opportunities
            ],
            "all_evaluated": [
                self._opportunity_dict(
                    o, event_intelligence=market_event_intel.get(o.market)
                )
                for o in all_scored
            ],
            "event_context": current_event.to_dict(),
            "event_intelligence": top_event_intel,
            "generation_metrics": {
                **funnel.to_dict(),
                "pre_risk_intel_count": pre_risk_count,
            },
            "no_opportunity_diagnosis": diagnosis.to_dict(),
            "data_quality": {
                "global_ok": dq.global_ok,
                "global_block_reason": dq.global_block_reason,
                "blocking_markets": list(dq.blocking_markets),
                "warning_markets": list(dq.warning_markets),
                "tradable_markets": list(dq.tradable_markets),
                "explanation": dq.explanation,
                "adaptive_thresholds": list(dq.adaptive_thresholds),
                "exclusions": [
                    {
                        "market": status.market,
                        "severity": status.severity,
                        "reasons": list(status.reasons),
                        "details": status.details,
                        "thresholds": status.thresholds,
                        "explanation": (
                            f"Excluded from ranking: {', '.join(status.reasons)}."
                            if status.severity == "block"
                            else f"Warning only: {', '.join(status.reasons)}."
                        ),
                    }
                    for status in dq.per_market_status
                    if status.severity in {"block", "warning"}
                ],
            },
            "trade_frequency": {
                "action": frequency.action,
                "actionable_count": frequency.actionable_count,
                "idle_allowed": frequency.idle_allowed,
                "explanation": (
                    frequency.explanation
                    if frequency.actionable_count > 0
                    else diagnosis.explanation
                ),
                "top_opportunity": (
                    self._opportunity_dict(
                        frequency.top_opportunity,
                        event_intelligence=market_event_intel.get(
                            frequency.top_opportunity.market
                        ),
                    )
                    if frequency.top_opportunity
                    else None
                ),
            },
            "upgrade": (
                {
                    "from_market": upgrade.from_market,
                    "to_market": upgrade.to_market,
                    "growth_delta": str(upgrade.growth_delta),
                    "recommended": upgrade.recommended,
                    "explanation": upgrade.explanation,
                }
                if upgrade
                else None
            ),
            "thresholds": {
                "min_conviction": self._settings.alpha_min_conviction_score,
                "weak_opportunity": self._settings.alpha_weak_opportunity_threshold,
                "rug_risk_block": self._settings.alpha_rug_risk_block_threshold,
            },
            "risk_intelligence": RiskIntelligenceService.report_to_dict(report),
            "ai_intelligence": {
                "enabled": ai_ctx.enabled,
                "active_classifications": ai_ctx.active_count,
                "opportunity_multiplier": str(ai_ctx.opportunity_multiplier),
                "reinforce_risk_off": ai_ctx.reinforce_risk_off,
                "explanation": ai_ctx.explanation,
            },
        }

    async def _historical_evidence_score(self, market: str) -> Decimal:
        row = await self._session.scalar(
            select(AssetWeight)
            .where(AssetWeight.market == market)
            .order_by(AssetWeight.created_utc.desc())
        )
        if row is None:
            return Decimal("40")
        if not row.promoted:
            return Decimal("30")
        return min(Decimal("100"), max(Decimal("0"), row.evidence_score * Decimal("100")))

    @staticmethod
    def _opportunity_dict(
        opp: RankedOpportunity,
        *,
        event_intelligence: dict | None = None,
    ) -> dict:
        payload = {
            "market": opp.market,
            "narrative_id": opp.narrative_id,
            "conviction_score": str(opp.conviction_score),
            "expected_growth_score": str(opp.expected_growth_score),
            "blocked": opp.blocked,
            "explanation": opp.explanation,
            "components": opp.components,
        }
        if event_intelligence is not None:
            payload["event_intelligence"] = event_intelligence
        return payload

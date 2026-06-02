from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.adaptive_risk_profile import AdaptiveRiskProfileService, RiskProfile
from app.capital_promotion import CapitalPromotionFramework, CapitalPromotionStatus
from app.circuit_breakers import CircuitBreakerService, count_consecutive_losses
from app.config import Settings
from app.correlation_engine import CorrelationAnalysis, CorrelationEngine
from app.data_quality import DataQualityService
from app.drawdown_protection import DrawdownProtectionService, DrawdownStatus
from app.exchange_health import ExchangeHealthService
from app.exchanges.bitvavo import BitvavoClient
from app.historical_data import fetch_stored_candles
from app.macro_context import MacroContext, MacroContextService
from app.market_calendar import MarketCalendarService, MarketCalendarStatus
from app.market_data import get_latest_snapshots
from app.market_regime import MarketRegimeDetector, RegimeDetection
from app.models import (
    AdaptiveRiskSnapshot,
    CapitalPromotionSnapshot,
    CorrelationSnapshot,
    DrawdownSnapshot,
    MarketRegimeSnapshot,
)
from app.portfolio import get_portfolio_state
from app.trade_frequency_controller import RankedOpportunity


@dataclass(frozen=True)
class TradingGate:
    can_trade: bool
    reason: str
    explanation: str


@dataclass(frozen=True)
class RiskIntelligenceReport:
    regime: RegimeDetection
    macro: MacroContext
    calendar: MarketCalendarStatus
    correlation: CorrelationAnalysis
    drawdown: DrawdownStatus
    risk_profile: RiskProfile
    capital_promotion: CapitalPromotionStatus
    trading_gate: TradingGate
    exchange_score_multiplier: Decimal
    explanation: str


class RiskIntelligenceService:
    """Orchestrate regime, macro, correlation, and adaptive risk intelligence."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._regime = MarketRegimeDetector(settings)
        self._macro = MacroContextService(session, settings)
        self._calendar = MarketCalendarService(session, settings)
        self._correlation = CorrelationEngine(settings)
        self._drawdown = DrawdownProtectionService(session, settings)
        self._risk_profile = AdaptiveRiskProfileService(settings)
        self._capital = CapitalPromotionFramework(session, settings)
        self._data_quality = DataQualityService(settings)
        self._circuit_breakers = CircuitBreakerService(session, settings)
        self._exchange = ExchangeHealthService(session, settings)

    async def build_report(
        self,
        *,
        client: BitvavoClient | None = None,
        persist: bool = True,
    ) -> RiskIntelligenceReport:
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        btc_candles = await fetch_stored_candles(
            self._session,
            market=self._settings.alpha_benchmark_market,
            timeframe=self._settings.alpha_timeframe,
        )
        eth_candles = await fetch_stored_candles(
            self._session,
            market="ETH-EUR",
            timeframe=self._settings.alpha_timeframe,
        )
        candle_map = await self._load_correlation_candles()
        latest_candle_map = {m: c[-1] for m, c in candle_map.items() if c}

        drawdown = await self._drawdown.evaluate(mark_prices=mark_prices)
        macro = await self._macro.build_context()
        regime = self._regime.detect(
            btc_candles,
            eth_candles=eth_candles,
            drawdown_pct=drawdown.drawdown_pct,
            macro_risk_off=macro.risk_off,
        )
        calendar = self._calendar.session_status()
        correlation = self._correlation.analyze(candle_map)
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )
        consecutive = await count_consecutive_losses(self._session)
        risk_profile = self._risk_profile.resolve(
            regime,
            macro,
            drawdown,
            portfolio_value=portfolio.total_value_eur,
            consecutive_losses=consecutive,
            volatility=regime.volatility,
        )
        capital = await self._capital.evaluate(
            portfolio_value=portfolio.total_value_eur,
            regime=regime,
            drawdown=drawdown,
        )

        exchange_healthy = True
        exchange_score = Decimal("1")
        if client is not None:
            exchange = await self._exchange.check(client)
            exchange_healthy = exchange.healthy
            exchange_score = exchange.score_multiplier

        dq = self._data_quality.analyze(
            snapshots,
            candle_map=latest_candle_map,
        )
        gate = await self._evaluate_trading_gate(
            dq_ok=dq.global_ok,
            dq_reason=dq.global_block_reason or "ok",
            dq_explanation=dq.explanation,
            exchange_healthy=exchange_healthy,
            btc_candles=btc_candles,
        )

        explanation = " | ".join(
            [
                regime.explanation,
                macro.explanation,
                correlation.explanation,
                drawdown.explanation,
                risk_profile.explanation,
                gate.explanation,
            ]
        )

        if persist:
            await self._persist_snapshots(
                regime,
                correlation,
                drawdown,
                risk_profile,
                capital,
            )

        return RiskIntelligenceReport(
            regime=regime,
            macro=macro,
            calendar=calendar,
            correlation=correlation,
            drawdown=drawdown,
            risk_profile=risk_profile,
            capital_promotion=capital,
            trading_gate=gate,
            exchange_score_multiplier=exchange_score,
            explanation=explanation,
        )

    async def _evaluate_trading_gate(
        self,
        *,
        dq_ok: bool,
        dq_reason: str,
        dq_explanation: str,
        exchange_healthy: bool,
        btc_candles: list,
    ) -> TradingGate:
        if not dq_ok:
            return TradingGate(
                can_trade=False,
                reason=dq_reason,
                explanation=f"Trading blocked globally: {dq_explanation}",
            )
        if not exchange_healthy:
            return TradingGate(
                can_trade=False,
                reason="exchange_unhealthy",
                explanation="Trading blocked: exchange health degraded.",
            )
        breakers = await self._circuit_breakers.check(
            btc_candles=btc_candles,
            data_quality_ok=dq_ok,
            exchange_healthy=exchange_healthy,
        )
        if not breakers.ok:
            return TradingGate(
                can_trade=False,
                reason=breakers.reason,
                explanation=f"Trading blocked: circuit breaker ({breakers.reason}).",
            )
        return TradingGate(
            can_trade=True,
            reason="ok",
            explanation="Trading gate open.",
        )

    async def _persist_snapshots(
        self,
        regime: RegimeDetection,
        correlation: CorrelationAnalysis,
        drawdown: DrawdownStatus,
        risk_profile: RiskProfile,
        capital: CapitalPromotionStatus,
    ) -> None:
        self._session.add(
            MarketRegimeSnapshot(
                regime=regime.regime,
                confidence=regime.confidence,
                tags_json={"tags": list(regime.tags)},
                metrics_json={
                    "return_pct": str(regime.return_pct),
                    "volatility": str(regime.volatility),
                    "insufficient_data": regime.insufficient_data,
                },
                explanation=regime.explanation,
                observed_utc=regime.observed_utc,
            )
        )
        self._session.add(
            CorrelationSnapshot(
                status=correlation.status,
                pairs_json={
                    "pairs": [
                        {
                            "market_a": p.market_a,
                            "market_b": p.market_b,
                            "correlation": str(p.correlation),
                        }
                        for p in correlation.pairs
                    ]
                },
                clusters_json={
                    "clusters": [list(c) for c in correlation.high_correlation_clusters]
                },
                allocation_multiplier=correlation.allocation_multiplier,
                explanation=correlation.explanation,
                observed_utc=datetime.now(UTC),
            )
        )
        self._session.add(
            DrawdownSnapshot(
                metrics_json={
                    "drawdown_pct": str(drawdown.drawdown_pct),
                    "daily": str(drawdown.daily_drawdown_pct),
                    "weekly": str(drawdown.weekly_drawdown_pct),
                    "monthly": str(drawdown.monthly_drawdown_pct),
                },
                block_new_entries=drawdown.block_new_entries,
                explanation=drawdown.explanation,
                observed_utc=drawdown.observed_utc,
            )
        )
        self._session.add(
            AdaptiveRiskSnapshot(
                risk_tier=risk_profile.risk_tier,
                profile_json={
                    "max_position_percent": str(risk_profile.max_position_percent),
                    "aggression_level": str(risk_profile.aggression_level),
                    "max_open_positions": risk_profile.max_open_positions,
                },
                explanation=risk_profile.explanation,
                observed_utc=datetime.now(UTC),
            )
        )
        self._session.add(
            CapitalPromotionSnapshot(
                recommended_capital_limit=capital.recommended_capital_limit,
                current_status=capital.current_status,
                checks_json={
                    "passed": list(capital.passed_checks),
                    "failed": list(capital.failed_checks),
                    "warnings": list(capital.warnings),
                },
                explanation=capital.explanation,
                observed_utc=datetime.now(UTC),
            )
        )
        await self._session.flush()

    async def _load_correlation_candles(self) -> dict:
        candle_map: dict = {}
        for market in self._settings.correlation_cluster_markets_list:
            candle_map[market] = await fetch_stored_candles(
                self._session,
                market=market,
                timeframe=self._settings.alpha_timeframe,
            )
        return candle_map

    def apply_to_opportunities(
        self,
        opportunities: list[RankedOpportunity],
        report: RiskIntelligenceReport,
        held_markets: set[str],
    ) -> list[RankedOpportunity]:
        if not report.trading_gate.can_trade:
            return []

        adjusted: list[RankedOpportunity] = []
        regime_mult = report.regime.opportunity_multiplier * report.macro.opportunity_multiplier
        profile_scale = report.risk_profile.position_scale
        exchange_mult = report.exchange_score_multiplier
        corr_analysis = report.correlation

        for opp in opportunities:
            corr_mult = self._correlation.market_allocation_multiplier(
                opp.market,
                corr_analysis,
                held_markets,
            )
            combined = regime_mult * profile_scale * corr_mult * exchange_mult
            if report.regime.insufficient_data:
                combined *= Decimal(str(self._settings.regime_insufficient_data_multiplier))
            new_growth = opp.expected_growth_score * combined
            new_conviction = max(
                Decimal("0"),
                min(
                    Decimal("100"),
                    opp.conviction_score + report.risk_profile.conviction_adjustment,
                ),
            )
            explanation = (
                f"{opp.explanation} | Risk intel: regime×{regime_mult:.2f}, "
                f"profile×{profile_scale:.2f}, corr×{corr_mult:.2f} → growth {new_growth:.1f}."
            )
            adjusted.append(
                RankedOpportunity(
                    market=opp.market,
                    narrative_id=opp.narrative_id,
                    conviction_score=new_conviction,
                    expected_growth_score=new_growth,
                    blocked=opp.blocked or report.drawdown.block_new_entries,
                    explanation=explanation,
                    components={
                        **opp.components,
                        "regime_multiplier": str(regime_mult),
                        "correlation_multiplier": str(corr_mult),
                        "risk_profile_tier": report.risk_profile.risk_tier,
                    },
                )
            )
        adjusted.sort(key=lambda item: item.expected_growth_score, reverse=True)
        return adjusted

    @staticmethod
    def report_to_dict(report: RiskIntelligenceReport) -> dict:
        return {
            "regime": {
                "regime": report.regime.regime,
                "primary": report.regime.regime,
                "confidence": str(report.regime.confidence),
                "insufficient_data": report.regime.insufficient_data,
                "tags": list(report.regime.tags),
                "return_pct": str(report.regime.return_pct),
                "volatility": str(report.regime.volatility),
                "opportunity_multiplier": str(report.regime.opportunity_multiplier),
                "observed_utc": report.regime.observed_utc.isoformat(),
                "explanation": report.regime.explanation,
            },
            "macro": {
                "composite_sentiment": str(report.macro.composite_sentiment),
                "composite_risk_impact": str(report.macro.composite_risk_impact),
                "risk_off": report.macro.risk_off,
                "event_count": report.macro.event_count,
                "active_events": list(report.macro.active_events),
                "opportunity_multiplier": str(report.macro.opportunity_multiplier),
                "ai_reinforced_risk_off": report.macro.ai_reinforced_risk_off,
                "ai_explanation": report.macro.ai_explanation,
                "explanation": report.macro.explanation,
            },
            "calendar": {
                "crypto_status": report.calendar.crypto_status,
                "us_equities_status": report.calendar.us_equities_status,
                "eu_equities_status": report.calendar.eu_equities_status,
                "observed_utc": report.calendar.observed_utc.isoformat(),
                "timezone": report.calendar.timezone,
                "notes": report.calendar.notes,
            },
            "correlation": {
                "status": report.correlation.status,
                "cluster_avg_correlation": str(report.correlation.cluster_avg_correlation),
                "allocation_multiplier": str(report.correlation.allocation_multiplier),
                "highly_correlated": report.correlation.highly_correlated,
                "high_correlation_clusters": [
                    list(cluster) for cluster in report.correlation.high_correlation_clusters
                ],
                "pairs": [
                    {
                        "market_a": pair.market_a,
                        "market_b": pair.market_b,
                        "correlation": str(pair.correlation),
                    }
                    for pair in report.correlation.pairs
                ],
                "explanation": report.correlation.explanation,
            },
            "drawdown": {
                "peak_value_eur": str(report.drawdown.peak_value_eur),
                "current_value_eur": str(report.drawdown.current_value_eur),
                "drawdown_pct": str(report.drawdown.drawdown_pct),
                "daily_drawdown_pct": str(report.drawdown.daily_drawdown_pct),
                "weekly_drawdown_pct": str(report.drawdown.weekly_drawdown_pct),
                "monthly_drawdown_pct": str(report.drawdown.monthly_drawdown_pct),
                "position_scale": str(report.drawdown.position_scale),
                "protection_active": report.drawdown.protection_active,
                "block_new_entries": report.drawdown.block_new_entries,
                "observed_utc": report.drawdown.observed_utc.isoformat(),
                "explanation": report.drawdown.explanation,
            },
            "risk_profile": {
                "risk_tier": report.risk_profile.risk_tier,
                "tier": report.risk_profile.tier,
                "max_position_percent": str(report.risk_profile.max_position_percent),
                "max_daily_loss_percent": str(report.risk_profile.max_daily_loss_percent),
                "max_weekly_loss_percent": str(report.risk_profile.max_weekly_loss_percent),
                "max_open_positions": report.risk_profile.max_open_positions,
                "aggression_level": str(report.risk_profile.aggression_level),
                "position_scale": str(report.risk_profile.position_scale),
                "explanation": report.risk_profile.explanation,
            },
            "capital_promotion": {
                "recommended_capital_limit": report.capital_promotion.recommended_capital_limit,
                "current_status": report.capital_promotion.current_status,
                "passed_checks": list(report.capital_promotion.passed_checks),
                "failed_checks": list(report.capital_promotion.failed_checks),
                "warnings": list(report.capital_promotion.warnings),
                "auto_increase": report.capital_promotion.auto_increase,
                "explanation": report.capital_promotion.explanation,
            },
            "trading_gate": {
                "can_trade": report.trading_gate.can_trade,
                "reason": report.trading_gate.reason,
                "explanation": report.trading_gate.explanation,
            },
            "explanation": report.explanation,
        }

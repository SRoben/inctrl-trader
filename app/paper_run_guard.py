from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.adaptive_risk_profile import AdaptiveRiskProfileService
from app.audit_service import AuditLogService
from app.capital_promotion import CapitalPromotionFramework
from app.circuit_breakers import CircuitBreakerService, count_consecutive_losses
from app.config import Settings
from app.correlation_engine import CorrelationEngine
from app.data_quality import DataQualityService
from app.decisions import STRATEGY_NAME
from app.drawdown_protection import DrawdownProtectionService
from app.exchange_health import ExchangeHealthService
from app.exchanges.bitvavo import BitvavoClient
from app.historical_data import fetch_stored_candles
from app.macro_context import MacroContextService
from app.market_calendar import MarketCalendarService
from app.market_data import get_latest_snapshots
from app.market_regime import MarketRegimeDetector
from app.portfolio import get_portfolio_state


@dataclass(frozen=True)
class PaperRunGuardResult:
    can_proceed: bool
    idle_reason: str
    explanation: str
    decision_context: dict
    tradable_markets: tuple[str, ...] = ()
    blocking_markets: tuple[str, ...] = ()
    warning_markets: tuple[str, ...] = ()


@dataclass(frozen=True)
class TradingGate:
    can_trade: bool
    reason: str
    explanation: str


class PaperRunGuard:
    """Evaluate all intelligence layers before paper run-once."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._regime = MarketRegimeDetector(settings)
        self._macro = MacroContextService(session, settings)
        self._calendar = MarketCalendarService(session, settings)
        self._correlation = CorrelationEngine(settings)
        self._drawdown = DrawdownProtectionService(session, settings)
        self._risk_profile = AdaptiveRiskProfileService(settings)
        self._data_quality = DataQualityService(settings)
        self._circuit_breakers = CircuitBreakerService(session, settings)
        self._exchange = ExchangeHealthService(session, settings)
        self._capital = CapitalPromotionFramework(session, settings)

    async def evaluate(
        self,
        client: BitvavoClient,
        *,
        correlation_id: str,
        decision_id: str,
        market: str | None = None,
    ) -> PaperRunGuardResult:
        audit = AuditLogService(self._session)
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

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
        latest_candle_map = {
            m: candles[-1] for m, candles in candle_map.items() if candles
        }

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
        exchange = await self._exchange.check(client)
        dq = self._data_quality.analyze(
            snapshots,
            candle_map=latest_candle_map,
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

        breakers = await self._circuit_breakers.check(
            market=market,
            strategy=STRATEGY_NAME,
            btc_candles=btc_candles,
            data_quality_ok=dq.global_ok,
            exchange_healthy=exchange.healthy,
        )

        context = {
            "correlation_id": correlation_id,
            "decision_id": decision_id,
            "regime": regime.regime,
            "regime_confidence": str(regime.confidence),
            "macro_risk_off": macro.risk_off,
            "calendar": calendar.crypto_status,
            "correlation_status": correlation.status,
            "exchange_healthy": exchange.healthy,
            "exchange_degraded": exchange.degraded,
            "data_quality_global_ok": dq.global_ok,
            "data_quality_blocking_markets": list(dq.blocking_markets),
            "data_quality_warning_markets": list(dq.warning_markets),
            "data_quality_tradable_markets": list(dq.tradable_markets),
            "risk_tier": risk_profile.risk_tier,
            "drawdown_pct": str(drawdown.drawdown_pct),
            "block_new_entries": drawdown.block_new_entries,
            "capital_status": capital.current_status,
        }

        if not dq.global_ok:
            reason = dq.global_block_reason or "data_quality_global_block"
            explanation = dq.explanation
        elif not exchange.healthy:
            reason = exchange.reason
            explanation = f"Idle: exchange unhealthy ({exchange.reason})."
        elif not breakers.ok:
            reason = breakers.reason
            explanation = f"Idle: circuit breaker ({breakers.reason})."
        elif drawdown.block_new_entries:
            reason = "drawdown_block_new_entries"
            explanation = (
                f"Idle: drawdown {drawdown.drawdown_pct:.2%} blocks new entries."
            )
        elif regime.insufficient_data:
            reason = "insufficient_regime_data"
            explanation = regime.explanation
        elif macro.risk_off and risk_profile.risk_tier in {"survival", "preservation"}:
            reason = "macro_risk_off"
            explanation = f"Idle: macro risk-off with tier {risk_profile.risk_tier}."
        else:
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="paper.guard.passed",
                event_source="paper_run_guard",
                payload_json=context,
            )
            return PaperRunGuardResult(
                can_proceed=True,
                idle_reason="ok",
                explanation=(
                    f"Paper run guard passed; {len(dq.tradable_markets)} tradable market(s). "
                    f"{dq.explanation}"
                ),
                decision_context=context,
                tradable_markets=dq.tradable_markets,
                blocking_markets=dq.blocking_markets,
                warning_markets=dq.warning_markets,
            )

        await audit.record_event(
            correlation_id=correlation_id,
            event_type="paper.guard.blocked",
            event_source="paper_run_guard",
            payload_json={**context, "idle_reason": reason, "explanation": explanation},
        )
        return PaperRunGuardResult(
            can_proceed=False,
            idle_reason=reason,
            explanation=explanation,
            decision_context=context,
            tradable_markets=dq.tradable_markets,
            blocking_markets=dq.blocking_markets,
            warning_markets=dq.warning_markets,
        )

    async def _load_correlation_candles(self) -> dict:
        candle_map: dict = {}
        for market in self._settings.correlation_cluster_markets_list:
            candle_map[market] = await fetch_stored_candles(
                self._session,
                market=market,
                timeframe=self._settings.alpha_timeframe,
            )
        return candle_map

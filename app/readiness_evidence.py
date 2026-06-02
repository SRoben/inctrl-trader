"""Collect evidence for live-readiness evaluation."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.data_quality import DataQualityService
from app.exchange_health import ExchangeHealthService
from app.market_data import get_latest_snapshots
from app.models import (
    AIClassification,
    AuditLog,
    BacktestResult,
    CircuitBreakerEvent,
    PaperTrade,
    TradingDecision,
    WalkForwardResult,
)
from app.performance_analytics import PerformanceAnalyticsService


@dataclass(frozen=True)
class ReadinessEvidence:
    decision_count: int
    trade_count: int
    audit_count: int
    backtest_count: int
    walk_forward_promoted: int
    ai_accepted_count: int
    risk_incident_count: int
    kill_switch_tested: bool
    data_quality_global_ok: bool
    exchange_healthy: bool
    drawdown_pct: Decimal
    drawdown_blocks_entries: bool
    total_return_pct: Decimal
    excess_return_vs_btc_pct: Decimal
    profit_factor: Decimal
    max_drawdown_pct: Decimal
    live_trading_enabled: bool
    missing_evidence: tuple[str, ...]
    explanation: str


class ReadinessEvidenceService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def collect(
        self,
        *,
        performance_summary: dict | None = None,
        benchmark_returns: dict[str, Decimal] | None = None,
    ) -> ReadinessEvidence:
        decision_count = int(
            await self._session.scalar(select(func.count(TradingDecision.id))) or 0
        )
        trade_count = int(
            await self._session.scalar(select(func.count(PaperTrade.id))) or 0
        )
        audit_count = int(
            await self._session.scalar(select(func.count(AuditLog.id))) or 0
        )
        backtest_count = int(
            await self._session.scalar(select(func.count(BacktestResult.id))) or 0
        )
        wf_promoted = int(
            await self._session.scalar(
                select(func.count(WalkForwardResult.id)).where(
                    WalkForwardResult.promoted.is_(True)
                )
            )
            or 0
        )
        ai_accepted = int(
            await self._session.scalar(
                select(func.count(AIClassification.id)).where(
                    AIClassification.accepted.is_(True)
                )
            )
            or 0
        )
        risk_incidents = int(
            await self._session.scalar(
                select(func.count(CircuitBreakerEvent.id)).where(
                    CircuitBreakerEvent.triggered.is_(True)
                )
            )
            or 0
        )

        kill_switch_tested = await self._kill_switch_tested()

        snapshots = await get_latest_snapshots(self._session)
        dq = DataQualityService(self._settings).analyze(snapshots)

        exchange = ExchangeHealthService(self._session, self._settings)
        exchange_status = await exchange.latest_status()
        exchange_healthy = exchange_status.healthy if exchange_status else False

        if performance_summary is None:
            if benchmark_returns is None:
                from app.benchmark_tracker import BenchmarkTracker

                points = await BenchmarkTracker(self._session, self._settings).compute_all(
                    persist=False
                )
                benchmark_returns = {p.benchmark_name: p.return_pct for p in points}
            perf = await PerformanceAnalyticsService(
                self._session, self._settings
            ).build_summary(benchmark_returns=benchmark_returns)
            performance_summary = perf.to_dict()

        from app.drawdown_protection import DrawdownProtectionService

        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        drawdown = await DrawdownProtectionService(self._session, self._settings).evaluate(
            mark_prices=mark_prices
        )

        missing: list[str] = []
        if backtest_count == 0:
            missing.append("backtest_results")
        if wf_promoted == 0:
            missing.append("walk_forward_promotion")
        if trade_count < self._settings.performance_min_trades_for_readiness:
            missing.append("paper_trades")
        if decision_count < self._settings.performance_min_decisions_for_readiness:
            missing.append("paper_decisions")
        if audit_count < self._settings.readiness_min_audit_events:
            missing.append("audit_events")

        if self._settings.ai_enabled and ai_accepted == 0:
            missing.append("ai_classifications")

        return ReadinessEvidence(
            decision_count=decision_count,
            trade_count=trade_count,
            audit_count=audit_count,
            backtest_count=backtest_count,
            walk_forward_promoted=wf_promoted,
            ai_accepted_count=ai_accepted,
            risk_incident_count=risk_incidents,
            kill_switch_tested=kill_switch_tested,
            data_quality_global_ok=dq.global_ok,
            exchange_healthy=exchange_healthy,
            drawdown_pct=drawdown.drawdown_pct,
            drawdown_blocks_entries=drawdown.block_new_entries,
            total_return_pct=Decimal(performance_summary["total_return_pct"]),
            excess_return_vs_btc_pct=Decimal(performance_summary["excess_return_vs_btc_pct"]),
            profit_factor=Decimal(performance_summary["profit_factor"]),
            max_drawdown_pct=Decimal(performance_summary["max_drawdown_pct"]),
            live_trading_enabled=self._settings.live_trading_enabled,
            missing_evidence=tuple(missing),
            explanation=(
                f"Evidence: {decision_count} decisions, {trade_count} trades, "
                f"{audit_count} audit events, {backtest_count} backtests."
            ),
        )

    async def _kill_switch_tested(self) -> bool:
        if not self._settings.readiness_require_kill_switch_test:
            return True
        rows = await self._session.execute(
            select(CircuitBreakerEvent).where(CircuitBreakerEvent.breaker_type == "kill_switch")
        )
        events = list(rows.scalars())
        activated = any(e.triggered and e.context_json.get("active") for e in events)
        deactivated = any(not e.triggered for e in events)
        return activated and deactivated

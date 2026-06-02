"""Live-readiness gate — recommendation only, never enables live trading."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import LiveReadinessSnapshot
from app.readiness_evidence import ReadinessEvidence, ReadinessEvidenceService

LIVE_READINESS_STATUSES = frozenset({
    "not_ready",
    "paper_validation_required",
    "review_required",
    "eligible_for_300_eur_pilot",
    "eligible_for_1000_eur_pilot",
    "eligible_for_5000_eur_review",
    "eligible_for_15000_eur_review",
})

CAPITAL_LIMIT_BY_STATUS = {
    "not_ready": "0_eur_live",
    "paper_validation_required": "0_eur_live",
    "review_required": "0_eur_live",
    "eligible_for_300_eur_pilot": "300_eur_live_candidate",
    "eligible_for_1000_eur_pilot": "1000_eur_live_candidate",
    "eligible_for_5000_eur_review": "5000_eur_live_candidate",
    "eligible_for_15000_eur_review": "15000_eur_live_candidate",
}


@dataclass(frozen=True)
class LiveReadinessStatus:
    status: str
    recommended_capital_limit: str
    passed_checks: tuple[str, ...]
    failed_checks: tuple[str, ...]
    warnings: tuple[str, ...]
    required_next_actions: tuple[str, ...]
    explanation: str
    observed_utc: datetime

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "recommended_capital_limit": self.recommended_capital_limit,
            "passed_checks": list(self.passed_checks),
            "failed_checks": list(self.failed_checks),
            "warnings": list(self.warnings),
            "required_next_actions": list(self.required_next_actions),
            "explanation": self.explanation,
            "observed_utc": self.observed_utc.isoformat(),
            "live_trading_enabled": False,
        }


class LiveReadinessGate:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._evidence_service = ReadinessEvidenceService(session, settings)

    async def evaluate(self, *, persist: bool = True) -> LiveReadinessStatus:
        from app.benchmark_tracker import BenchmarkTracker
        from app.performance_analytics import PerformanceAnalyticsService

        benchmark_points = await BenchmarkTracker(self._session, self._settings).compute_all(
            persist=False
        )
        benchmark_returns = {p.benchmark_name: p.return_pct for p in benchmark_points}
        perf = await PerformanceAnalyticsService(self._session, self._settings).build_summary(
            benchmark_returns=benchmark_returns
        )
        evidence = await self._evidence_service.collect(
            performance_summary=perf.to_dict(),
            benchmark_returns=benchmark_returns,
        )
        status = self._resolve_status(evidence, perf.profit_factor)
        passed = status_result_passed(evidence, perf)
        failed = status_result_failed(evidence, self._settings)
        result = LiveReadinessStatus(
            status=status,
            recommended_capital_limit=CAPITAL_LIMIT_BY_STATUS[status],
            passed_checks=passed,
            failed_checks=failed,
            warnings=status_result_warnings(evidence),
            required_next_actions=status_result_actions(evidence, status, failed),
            explanation=self._build_explanation(evidence, status),
            observed_utc=datetime.now(UTC),
        )
        if persist:
            self._session.add(
                LiveReadinessSnapshot(
                    status=result.status,
                    recommended_capital_limit=result.recommended_capital_limit,
                    passed_checks_json={"checks": list(result.passed_checks)},
                    failed_checks_json={"checks": list(result.failed_checks)},
                    warnings_json={"warnings": list(result.warnings)},
                    required_next_actions_json={"actions": list(result.required_next_actions)},
                    explanation=result.explanation,
                    observed_utc=result.observed_utc,
                )
            )
            await self._session.flush()
        return result

    def _resolve_status(self, evidence: ReadinessEvidence, profit_factor: Decimal) -> str:
        if evidence.decision_count <= self._settings.readiness_fresh_system_max_decisions:
            return "not_ready"

        failed = status_result_failed(evidence, self._settings)
        failed_set = set(failed)
        hard_blocks = {
            "insufficient_paper_trades",
            "insufficient_signals",
            "audit_gaps",
            "data_quality_global_block",
            "exchange_unhealthy",
            "excessive_drawdown",
            "benchmark_underperformance",
            "unresolved_risk_incidents",
            "kill_switch_untested",
            "missing_backtest_evidence",
            "missing_walk_forward_evidence",
        }
        if failed_set & hard_blocks:
            if evidence.trade_count < self._settings.performance_min_trades_for_readiness:
                return "paper_validation_required"
            return "not_ready"

        if failed_set:
            return "review_required"

        if (
            evidence.trade_count >= self._settings.performance_min_trades_for_readiness
            and evidence.total_return_pct > 0
            and evidence.excess_return_vs_btc_pct
            >= Decimal(str(self._settings.performance_min_excess_return_vs_btc))
            and profit_factor >= Decimal(str(self._settings.performance_min_profit_factor))
            and not evidence.drawdown_blocks_entries
        ):
            tiers = self._settings.capital_promotion_tiers_list
            if evidence.total_return_pct >= Decimal("0.15") and len(tiers) >= 4:
                return "eligible_for_15000_eur_review"
            if evidence.total_return_pct >= Decimal("0.10") and len(tiers) >= 3:
                return "eligible_for_5000_eur_review"
            if evidence.trade_count >= tiers[1] if len(tiers) > 1 else 20:
                return "eligible_for_1000_eur_pilot"
            return "eligible_for_300_eur_pilot"

        return "paper_validation_required"

    @staticmethod
    def _build_explanation(evidence: ReadinessEvidence, status: str) -> str:
        return (
            f"Live readiness '{status}'. {evidence.explanation} "
            "Live trading remains DISABLED — pilot eligibility is a recommendation only."
        )


def status_result_passed(evidence: ReadinessEvidence, perf) -> tuple[str, ...]:
    passed: list[str] = []
    if evidence.audit_count >= 1:
        passed.append("audit_trail_present")
    if evidence.backtest_count > 0:
        passed.append("backtest_evidence")
    if evidence.walk_forward_promoted > 0:
        passed.append("walk_forward_promoted")
    if evidence.data_quality_global_ok:
        passed.append("data_quality_ok")
    if evidence.exchange_healthy:
        passed.append("exchange_healthy")
    if evidence.kill_switch_tested:
        passed.append("kill_switch_tested")
    if not evidence.live_trading_enabled:
        passed.append("live_trading_disabled_as_expected")
    if perf and perf.number_of_trades > 0:
        passed.append("paper_trades_present")
    if evidence.total_return_pct > 0:
        passed.append("positive_paper_return")
    return tuple(passed)


def status_result_failed(evidence: ReadinessEvidence, settings: Settings) -> tuple[str, ...]:
    failed: list[str] = []
    if evidence.decision_count < settings.performance_min_decisions_for_readiness:
        failed.append("insufficient_signals")
    if evidence.trade_count < settings.performance_min_trades_for_readiness:
        failed.append("insufficient_paper_trades")
    if evidence.audit_count < settings.readiness_min_audit_events:
        failed.append("audit_gaps")
    if not evidence.data_quality_global_ok:
        failed.append("data_quality_global_block")
    if not evidence.exchange_healthy:
        failed.append("exchange_unhealthy")
    if evidence.max_drawdown_pct > Decimal(str(settings.performance_max_drawdown_pct)):
        failed.append("excessive_drawdown")
    if evidence.excess_return_vs_btc_pct < Decimal(
        str(settings.performance_min_excess_return_vs_btc)
    ):
        failed.append("benchmark_underperformance")
    if evidence.risk_incident_count > 3:
        failed.append("unresolved_risk_incidents")
    if not evidence.kill_switch_tested:
        failed.append("kill_switch_untested")
    if evidence.backtest_count == 0:
        failed.append("missing_backtest_evidence")
    if evidence.walk_forward_promoted == 0:
        failed.append("missing_walk_forward_evidence")
    return tuple(failed)


def status_result_warnings(evidence: ReadinessEvidence) -> tuple[str, ...]:
    warnings: list[str] = []
    if evidence.live_trading_enabled:
        warnings.append("live_trading_flag_enabled_in_config")
    if evidence.missing_evidence:
        warnings.append(f"missing_evidence:{','.join(evidence.missing_evidence)}")
    if evidence.ai_accepted_count == 0:
        warnings.append("no_accepted_ai_classifications")
    return tuple(warnings)


def status_result_actions(
    evidence: ReadinessEvidence,
    status: str,
    failed: tuple[str, ...],
) -> tuple[str, ...]:
    actions: list[str] = []
    if status == "not_ready":
        actions.append("Continue paper trading and accumulate audit evidence.")
    if "insufficient_paper_trades" in failed:
        actions.append(
            "Increase paper trading activity to meet minimum trade threshold."
        )
    if not evidence.kill_switch_tested:
        actions.append("Test kill switch: activate and deactivate via API.")
    if not evidence.data_quality_global_ok:
        actions.append("Run market harvest and resolve data quality blocks.")
    if status.startswith("eligible_"):
        actions.append("Manual review required before any live pilot — not auto-enabled.")
    return tuple(actions)

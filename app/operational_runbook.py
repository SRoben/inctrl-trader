"""Operational runbook for daily and pre-live procedures."""

from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class RunbookSection:
    title: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class OperationalRunbook:
    daily_startup_checks: tuple[RunbookSection, ...]
    pre_live_checklist: tuple[RunbookSection, ...]
    emergency_stop_procedure: tuple[str, ...]
    explanation: str

    def to_dict(self) -> dict:
        return {
            "daily_startup_checks": [
                {"title": s.title, "items": list(s.items)} for s in self.daily_startup_checks
            ],
            "pre_live_checklist": [
                {"title": s.title, "items": list(s.items)} for s in self.pre_live_checklist
            ],
            "emergency_stop_procedure": list(self.emergency_stop_procedure),
            "explanation": self.explanation,
        }


class OperationalRunbookService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def build(self) -> OperationalRunbook:
        return OperationalRunbook(
            daily_startup_checks=(
                RunbookSection(
                    title="Health and connectivity",
                    items=(
                        "GET /health/live — API process up.",
                        "GET /health/ready — database reachable.",
                        "GET /exchange/health — Bitvavo read-only API healthy.",
                        "GET /clock/status — clock drift within MAX_CLOCK_DRIFT_MS.",
                    ),
                ),
                RunbookSection(
                    title="Market data",
                    items=(
                        "POST /market/harvest/run — refresh ticker snapshots.",
                        "GET /data-quality/status — no global block; "
                        "review per-market diagnostics.",
                        "GET /data-quality/debug — full rule trace if any market blocked.",
                    ),
                ),
                RunbookSection(
                    title="Risk intelligence",
                    items=(
                        "GET /risk/status — regime, macro, correlation, drawdown.",
                        "GET /risk/circuit-breakers — no unexpected active breakers.",
                        "GET /live-readiness/status — confirm paper validation state.",
                    ),
                ),
                RunbookSection(
                    title="Performance",
                    items=(
                        "GET /performance/summary — paper return vs benchmarks.",
                        "POST /performance/evaluate-signals — refresh signal outcome tracking.",
                    ),
                ),
            ),
            pre_live_checklist=(
                RunbookSection(
                    title="Evidence",
                    items=(
                        "Backtest results present (GET /backtest/results).",
                        "Walk-forward promoted strategy (GET /walk-forward/results).",
                        f"Minimum {self._settings.performance_min_trades_for_readiness} "
                        "paper trades.",
                        f"Minimum {self._settings.performance_min_decisions_for_readiness} "
                        "decisions in audit trail.",
                    ),
                ),
                RunbookSection(
                    title="Safety",
                    items=(
                        "Kill switch tested: POST then DELETE /paper/kill-switch.",
                        "LIVE_TRADING_ENABLED=false in environment.",
                        "GET /live-readiness/status — eligible tier with zero failed hard blocks.",
                        "Manual capital promotion review — never auto-enabled.",
                    ),
                ),
                RunbookSection(
                    title="Operations",
                    items=(
                        "GET /hosting/readiness — deployment prerequisites.",
                        "GET /operations/runbook — this checklist.",
                        "Tax export smoke test: GET /tax/monthly-csv?month=YYYY-MM.",
                        "Database backup verified for production host.",
                    ),
                ),
            ),
            emergency_stop_procedure=(
                "1. POST /paper/kill-switch — activate global kill switch immediately.",
                "2. Verify GET /risk/circuit-breakers shows kill_switch active.",
                "3. Confirm POST /paper/run-once returns idle with kill_switch reason.",
                "4. Review audit logs: GET /audit/logs?correlation_id=<id>.",
                "5. Do not enable live trading — paper halt only.",
                "6. Investigate data quality, exchange health, and drawdown before re-enabling.",
            ),
            explanation=(
                "Paper-only operational runbook. Live order placement is not available "
                "in this build."
            ),
        )

"""In-process paper trading worker runtime state (manual and scheduler modes)."""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.paper_trading_worker import WorkerRunOnceResult


@dataclass
class WorkerRuntimeState:
    running: bool = False
    scheduler_enabled: bool = False
    started_utc: datetime | None = None
    stopped_utc: datetime | None = None
    last_run_utc: datetime | None = None
    last_decision_id: str | None = None
    last_status: str | None = None
    last_reason: str | None = None
    run_count: int = 0


_runtime = WorkerRuntimeState()


@dataclass(frozen=True)
class WorkerStatus:
    running: bool
    scheduler_enabled: bool
    started_utc: str | None
    stopped_utc: str | None
    last_run_utc: str | None
    last_decision_id: str | None
    last_status: str | None
    last_reason: str | None
    run_count: int
    explanation: str

    def to_dict(self) -> dict:
        return {
            "running": self.running,
            "scheduler_enabled": self.scheduler_enabled,
            "started_utc": self.started_utc,
            "stopped_utc": self.stopped_utc,
            "last_run_utc": self.last_run_utc,
            "last_decision_id": self.last_decision_id,
            "last_status": self.last_status,
            "last_reason": self.last_reason,
            "run_count": self.run_count,
            "explanation": self.explanation,
        }


class TradingWorkerService:
    """Tracks worker lifecycle; run-once invokes existing paper pipeline only."""

    def status(self) -> WorkerStatus:
        state = _runtime
        if state.running and state.scheduler_enabled:
            explanation = "Worker scheduler running."
        elif state.running:
            explanation = "Worker running in manual mode."
        elif state.run_count > 0:
            explanation = f"Worker idle; {state.run_count} manual run(s) recorded."
        else:
            explanation = "Worker stopped; no runs recorded yet."
        return self._to_status(state, explanation)

    def start(self) -> WorkerStatus:
        now = datetime.now(UTC)
        state = _runtime
        state.running = True
        state.started_utc = now
        state.stopped_utc = None
        return self._to_status(
            state,
            "Worker started.",
        )

    def stop(self) -> WorkerStatus:
        now = datetime.now(UTC)
        state = _runtime
        state.running = False
        state.stopped_utc = now
        return self._to_status(state, "Worker stopped.")

    def set_scheduler_enabled(self, enabled: bool) -> WorkerStatus:
        state = _runtime
        state.scheduler_enabled = enabled
        return self._to_status(state, "Scheduler mode updated.")

    def record_run(self, result: WorkerRunOnceResult) -> None:
        now = datetime.now(UTC)
        state = _runtime
        state.last_run_utc = now
        state.last_decision_id = result.decision_id
        state.last_status = result.paper_status or result.status
        state.last_reason = result.paper_reason or result.reason
        state.run_count += 1

    def _to_status(self, state: WorkerRuntimeState, explanation: str) -> WorkerStatus:
        return WorkerStatus(
            running=state.running,
            scheduler_enabled=state.scheduler_enabled,
            started_utc=_iso(state.started_utc),
            stopped_utc=_iso(state.stopped_utc),
            last_run_utc=_iso(state.last_run_utc),
            last_decision_id=state.last_decision_id,
            last_status=state.last_status,
            last_reason=state.last_reason,
            run_count=state.run_count,
            explanation=explanation,
        )


def reset_worker_runtime_for_tests() -> None:
    global _runtime
    _runtime = WorkerRuntimeState()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()

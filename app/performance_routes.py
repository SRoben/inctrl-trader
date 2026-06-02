from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.benchmark_tracker import BenchmarkTracker
from app.config import Settings, get_settings
from app.database import get_session
from app.hosting_readiness import HostingReadinessService
from app.live_readiness_gate import LiveReadinessGate
from app.models import SignalOutcomeEvaluation
from app.operational_runbook import OperationalRunbookService
from app.performance_analytics import PerformanceAnalyticsService
from app.signal_outcome_evaluator import SignalOutcomeEvaluator

router = APIRouter(tags=["performance"])


@router.get("/performance/summary")
async def get_performance_summary(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    tracker = BenchmarkTracker(session, settings)
    points = await tracker.compute_all(persist=False)
    benchmark_returns = {p.benchmark_name: p.return_pct for p in points}
    summary = await PerformanceAnalyticsService(session, settings).build_summary(
        benchmark_returns=benchmark_returns
    )
    return summary.to_dict()


@router.get("/performance/monthly")
async def get_performance_monthly(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    monthly = await PerformanceAnalyticsService(session, settings).monthly_returns()
    return {"monthly_returns": monthly}


@router.get("/performance/benchmarks")
async def get_performance_benchmarks_paper(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    points = await BenchmarkTracker(session, settings).compute_all(persist=True)
    return {"benchmarks": BenchmarkTracker.to_dict_list(points)}


@router.post("/performance/evaluate-signals")
async def evaluate_signals(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    records = await SignalOutcomeEvaluator(session, settings).evaluate_all(persist=True)
    await session.commit()
    return {
        "evaluated": len(records),
        "outcomes": [
            {
                "decision_id": r.decision_id,
                "market": r.market,
                "outcome": r.outcome,
                "explanation": r.explanation,
            }
            for r in records
        ],
    }


@router.get("/signals/outcomes")
async def get_signal_outcomes(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: int = 50,
) -> dict[str, Any]:
    rows = await session.execute(
        select(SignalOutcomeEvaluation)
        .order_by(SignalOutcomeEvaluation.evaluation_timestamp.desc())
        .limit(min(max(limit, 1), 200))
    )
    outcomes = [
        {
            "decision_id": row.decision_id,
            "market": row.market,
            "strategy_source": row.strategy_source,
            "signal_timestamp": row.signal_timestamp.isoformat(),
            "entry_price": str(row.entry_price) if row.entry_price else None,
            "current_price": str(row.current_price) if row.current_price else None,
            "max_runup_pct": str(row.max_runup_pct) if row.max_runup_pct else None,
            "max_drawdown_pct": str(row.max_drawdown_pct) if row.max_drawdown_pct else None,
            "outcome": row.outcome,
            "holding_duration_seconds": row.holding_duration_seconds,
            "evaluation_timestamp": row.evaluation_timestamp.isoformat(),
            "explanation": row.explanation,
            "metrics": row.metrics_json,
        }
        for row in rows.scalars()
    ]
    return {"count": len(outcomes), "outcomes": outcomes}


@router.get("/live-readiness/status")
async def get_live_readiness_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    status = await LiveReadinessGate(session, settings).evaluate(persist=True)
    await session.commit()
    return status.to_dict()


@router.get("/operations/runbook")
async def get_operations_runbook(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    return OperationalRunbookService(settings).build().to_dict()


@router.get("/hosting/readiness")
async def get_hosting_readiness(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    return HostingReadinessService(settings).assess().to_dict()

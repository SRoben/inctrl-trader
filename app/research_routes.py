from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.correlation import get_correlation_id
from app.database import get_session
from app.exchanges.bitvavo import BitvavoClient
from app.historical_data import import_historical_candles, validate_timeframe
from app.models import (
    AssetWeight,
    BacktestResult,
    BenchmarkResult,
    HistoricalCandle,
    StrategyWeight,
    WalkForwardResult,
)
from app.research_evidence import ResearchEvidenceService
from app.research_runner import execute_research_pipeline

router = APIRouter(tags=["research"])


def _raise_validation_error(exc: ValueError) -> None:
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=str(exc),
    ) from exc


class HistoricalImportRequest(BaseModel):
    market: str = Field(min_length=3)
    timeframe: str = Field(min_length=2)
    limit: int | None = Field(default=None, ge=1, le=1440)


class BacktestRunRequest(BaseModel):
    market: str = Field(min_length=3)
    timeframe: str = Field(min_length=2)
    strategy: str = Field(default="sma_cross", min_length=1)


@router.post("/historical/import")
async def historical_import(
    body: HistoricalImportRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    try:
        validate_timeframe(body.timeframe)
    except ValueError as exc:
        _raise_validation_error(exc)

    async with BitvavoClient(settings) as client:
        result = await import_historical_candles(
            session,
            settings,
            client,
            market=body.market,
            timeframe=body.timeframe,
            limit=body.limit,
        )
    return {
        "status": "ok",
        "inserted": result.inserted,
        "skipped": result.skipped,
        "market": result.market,
        "timeframe": result.timeframe,
    }


@router.get("/historical/candles")
async def get_historical_candles(
    session: Annotated[AsyncSession, Depends(get_session)],
    market: Annotated[str, Query(min_length=3)],
    timeframe: Annotated[str, Query(min_length=2)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[dict[str, Any]]:
    try:
        validate_timeframe(timeframe)
    except ValueError as exc:
        _raise_validation_error(exc)

    result = await session.execute(
        select(HistoricalCandle)
        .where(HistoricalCandle.market == market, HistoricalCandle.timeframe == timeframe)
        .order_by(HistoricalCandle.candle_start_utc.desc())
        .limit(limit)
    )
    return [
        {
            "market": row.market,
            "timeframe": row.timeframe,
            "open": str(row.open),
            "high": str(row.high),
            "low": str(row.low),
            "close": str(row.close),
            "volume": str(row.volume),
            "candle_start_utc": row.candle_start_utc.isoformat(),
        }
        for row in result.scalars()
    ]


@router.post("/backtest/run")
async def backtest_run(
    body: BacktestRunRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    correlation_id = get_correlation_id()
    if not correlation_id:
        raise HTTPException(status_code=500, detail="correlation_id unavailable")
    try:
        validate_timeframe(body.timeframe)
        return await execute_research_pipeline(
            session,
            settings,
            correlation_id=correlation_id,
            market=body.market,
            timeframe=body.timeframe,
            strategy=body.strategy,
        )
    except ValueError as exc:
        _raise_validation_error(exc)


@router.get("/backtest/results")
async def get_backtest_results(
    session: Annotated[AsyncSession, Depends(get_session)],
    run_id: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    if run_id:
        result = await session.scalar(select(BacktestResult).where(BacktestResult.run_id == run_id))
        if result is None:
            return []
        return [_backtest_result_dict(result)]

    rows = await session.execute(
        select(BacktestResult)
        .order_by(BacktestResult.created_utc.desc())
        .limit(20)
    )
    return [_backtest_result_dict(row) for row in rows.scalars()]


@router.get("/walk-forward/results")
async def get_walk_forward_results(
    session: Annotated[AsyncSession, Depends(get_session)],
    run_id: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    query = select(WalkForwardResult).order_by(WalkForwardResult.created_utc.desc()).limit(20)
    if run_id:
        query = select(WalkForwardResult).where(WalkForwardResult.run_id == run_id)
    rows = await session.execute(query)
    return [
        {
            "run_id": row.run_id,
            "strategy": row.strategy,
            "market": row.market,
            "timeframe": row.timeframe,
            "train_score": str(row.train_score),
            "test_score": str(row.test_score),
            "combined_score": str(row.combined_score),
            "promoted": row.promoted,
            "reason": row.reason,
        }
        for row in rows.scalars()
    ]


@router.get("/learning/strategy-weights")
async def get_strategy_weights(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict[str, Any]]:
    rows = await session.execute(
        select(StrategyWeight).order_by(StrategyWeight.created_utc.desc()).limit(20)
    )
    return [
        {
            "strategy": row.strategy,
            "weight": str(row.weight),
            "confidence_threshold": str(row.confidence_threshold),
            "evidence_score": str(row.evidence_score),
            "promoted": row.promoted,
            "source_run_id": row.source_run_id,
        }
        for row in rows.scalars()
    ]


@router.get("/learning/asset-weights")
async def get_asset_weights(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict[str, Any]]:
    rows = await session.execute(
        select(AssetWeight)
        .order_by(AssetWeight.created_utc.desc())
        .limit(20)
    )
    return [
        {
            "market": row.market,
            "weight": str(row.weight),
            "drawdown_penalty": str(row.drawdown_penalty),
            "evidence_score": str(row.evidence_score),
            "promoted": row.promoted,
            "source_run_id": row.source_run_id,
        }
        for row in rows.scalars()
    ]


@router.get("/performance/benchmarks")
async def get_performance_benchmarks(
    session: Annotated[AsyncSession, Depends(get_session)],
    run_id: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    query = select(BenchmarkResult).order_by(BenchmarkResult.created_utc.desc()).limit(20)
    if run_id:
        query = select(BenchmarkResult).where(BenchmarkResult.run_id == run_id)
    rows = await session.execute(query)
    return [
        {
            "run_id": row.run_id,
            "benchmark_name": row.benchmark_name,
            "market": row.market,
            "total_return": str(row.total_return),
        }
        for row in rows.scalars()
    ]


@router.get("/research/evidence")
async def get_research_evidence(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = ResearchEvidenceService(session, settings)
    return await service.build_evidence_report()


def _backtest_result_dict(result: BacktestResult) -> dict[str, Any]:
    return {
        "run_id": result.run_id,
        "total_return": str(result.total_return),
        "max_drawdown": str(result.max_drawdown),
        "win_rate": str(result.win_rate),
        "profit_factor": str(result.profit_factor),
        "average_win": str(result.average_win),
        "average_loss": str(result.average_loss),
        "average_win_loss_ratio": str(result.average_win_loss_ratio),
        "number_of_trades": result.number_of_trades,
        "benchmark_return": str(result.benchmark_return),
        "excess_return": str(result.excess_return),
        "risk_adjusted_score": str(result.risk_adjusted_score),
    }

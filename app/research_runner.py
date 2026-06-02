import uuid
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.backtesting import (
    STRATEGY_SMA_CROSS,
    BacktestMetrics,
    candles_to_bars,
    run_backtest,
)
from app.benchmarks import compute_benchmarks
from app.config import Settings
from app.historical_data import fetch_stored_candles
from app.learning import LearningService
from app.models import (
    BacktestResult,
    BacktestRun,
    BenchmarkResult,
    WalkForwardResult,
)
from app.performance_attribution import attribute_performance
from app.signal_outcomes import persist_signal_outcomes
from app.walk_forward import evaluate_walk_forward


async def execute_research_pipeline(
    session: AsyncSession,
    settings: Settings,
    *,
    correlation_id: str,
    market: str,
    timeframe: str,
    strategy: str = STRATEGY_SMA_CROSS,
) -> dict:
    run_id = str(uuid.uuid4())
    candles = await fetch_stored_candles(session, market=market, timeframe=timeframe)
    if len(candles) < settings.walk_forward_min_sample_size * 2:
        raise ValueError("insufficient historical candles")

    bars = candles_to_bars(candles)
    benchmarks = compute_benchmarks(bars, settings, market=market)
    primary_benchmark = benchmarks[0].total_return if benchmarks else Decimal("0")

    metrics = run_backtest(bars, settings, benchmark_return=primary_benchmark)
    walk_forward = evaluate_walk_forward(bars, settings)
    attribution = attribute_performance(metrics)

    session.add(
        BacktestRun(
            run_id=run_id,
            correlation_id=correlation_id,
            strategy=strategy,
            market=market,
            timeframe=timeframe,
            status="completed",
            config_json={
                "fee_rate": settings.backtest_fee_rate,
                "spread_bps": settings.backtest_spread_bps,
                "slippage_bps": settings.backtest_slippage_bps,
            },
        )
    )
    session.add(
        BacktestResult(
            run_id=run_id,
            total_return=metrics.total_return,
            max_drawdown=metrics.max_drawdown,
            win_rate=metrics.win_rate,
            profit_factor=metrics.profit_factor,
            average_win=metrics.average_win,
            average_loss=metrics.average_loss,
            average_win_loss_ratio=metrics.average_win_loss_ratio,
            number_of_trades=metrics.number_of_trades,
            benchmark_return=metrics.benchmark_return,
            excess_return=metrics.excess_return,
            risk_adjusted_score=metrics.risk_adjusted_score,
            metrics_json={
                "attribution": {
                    "strategy_return": str(attribution.strategy_return),
                    "benchmark_return": str(attribution.benchmark_return),
                    "excess_return": str(attribution.excess_return),
                    "drawdown_contribution": str(attribution.drawdown_contribution),
                }
            },
        )
    )
    session.add(
        WalkForwardResult(
            run_id=run_id,
            strategy=strategy,
            market=market,
            timeframe=timeframe,
            train_score=walk_forward.train_metrics.risk_adjusted_score,
            test_score=walk_forward.test_metrics.risk_adjusted_score,
            combined_score=walk_forward.combined_score,
            train_trades=walk_forward.train_metrics.number_of_trades,
            test_trades=walk_forward.test_metrics.number_of_trades,
            max_drawdown=walk_forward.test_metrics.max_drawdown,
            promoted=walk_forward.promoted,
            reason=walk_forward.reason,
            metrics_json={
                "train_return": str(walk_forward.train_metrics.total_return),
                "test_return": str(walk_forward.test_metrics.total_return),
            },
        )
    )
    for benchmark in benchmarks:
        session.add(
            BenchmarkResult(
                run_id=run_id,
                benchmark_name=benchmark.benchmark_name,
                market=benchmark.market,
                total_return=benchmark.total_return,
                metrics_json={"total_return": str(benchmark.total_return)},
            )
        )

    await persist_signal_outcomes(
        session,
        run_id=run_id,
        market=market,
        timeframe=timeframe,
        strategy=strategy,
        trades=metrics.trades,
    )

    learning = LearningService(session, settings)
    strategy_weight, asset_weight = await learning.update_from_research(
        correlation_id=correlation_id,
        run_id=run_id,
        strategy=strategy,
        market=market,
        backtest=metrics,
        walk_forward=walk_forward,
    )

    await session.flush()
    return {
        "run_id": run_id,
        "metrics": _metrics_to_dict(metrics),
        "walk_forward": {
            "promoted": walk_forward.promoted,
            "reason": walk_forward.reason,
            "combined_score": str(walk_forward.combined_score),
        },
        "learning": {
            "strategy_promoted": strategy_weight.promoted,
            "asset_promoted": asset_weight.promoted,
        },
    }


def _metrics_to_dict(metrics: BacktestMetrics) -> dict[str, str | int]:
    return {
        "total_return": str(metrics.total_return),
        "max_drawdown": str(metrics.max_drawdown),
        "win_rate": str(metrics.win_rate),
        "profit_factor": str(metrics.profit_factor),
        "average_win": str(metrics.average_win),
        "average_loss": str(metrics.average_loss),
        "average_win_loss_ratio": str(metrics.average_win_loss_ratio),
        "number_of_trades": metrics.number_of_trades,
        "benchmark_return": str(metrics.benchmark_return),
        "excess_return": str(metrics.excess_return),
        "risk_adjusted_score": str(metrics.risk_adjusted_score),
    }

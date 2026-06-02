from dataclasses import dataclass
from decimal import Decimal

from app.backtesting import BacktestMetrics


@dataclass(frozen=True)
class PerformanceAttribution:
    strategy_return: Decimal
    benchmark_return: Decimal
    excess_return: Decimal
    drawdown_contribution: Decimal
    fee_drag_estimate: Decimal


def attribute_performance(metrics: BacktestMetrics) -> PerformanceAttribution:
    fee_drag = metrics.average_loss * Decimal("0")  # placeholder structural field
    if metrics.number_of_trades > 0:
        fee_drag = abs(metrics.average_win + metrics.average_loss) * Decimal("0.01")
    return PerformanceAttribution(
        strategy_return=metrics.total_return,
        benchmark_return=metrics.benchmark_return,
        excess_return=metrics.excess_return,
        drawdown_contribution=metrics.max_drawdown,
        fee_drag_estimate=fee_drag,
    )

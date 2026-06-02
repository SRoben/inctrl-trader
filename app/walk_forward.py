from dataclasses import dataclass
from decimal import Decimal

from app.backtesting import BacktestMetrics, CandleBar, run_backtest
from app.config import Settings


@dataclass(frozen=True)
class WalkForwardSplit:
    train_bars: list[CandleBar]
    test_bars: list[CandleBar]
    train_start_index: int
    test_start_index: int


@dataclass(frozen=True)
class WalkForwardEvaluation:
    train_metrics: BacktestMetrics
    test_metrics: BacktestMetrics
    combined_score: Decimal
    promoted: bool
    reason: str


def split_walk_forward(bars: list[CandleBar], settings: Settings) -> WalkForwardSplit:
    if len(bars) < settings.walk_forward_min_sample_size * 2:
        raise ValueError("insufficient candles for walk-forward split")
    split_index = int(len(bars) * settings.walk_forward_train_ratio)
    split_index = max(split_index, settings.backtest_slow_ma_period + 1)
    if split_index >= len(bars) - 1:
        split_index = len(bars) - 2
    return WalkForwardSplit(
        train_bars=bars[:split_index],
        test_bars=bars[split_index:],
        train_start_index=0,
        test_start_index=split_index,
    )


def evaluate_walk_forward(
    bars: list[CandleBar],
    settings: Settings,
) -> WalkForwardEvaluation:
    split = split_walk_forward(bars, settings)
    train_metrics = run_backtest(split.train_bars, settings)
    test_metrics = run_backtest(split.test_bars, settings)

    train_score = train_metrics.risk_adjusted_score
    test_score = test_metrics.risk_adjusted_score
    combined = (train_score + test_score) / Decimal("2")

    drawdown_penalty = test_metrics.max_drawdown * Decimal(
        str(settings.walk_forward_max_drawdown_penalty)
    )
    combined -= drawdown_penalty

    sample_ok = (
        train_metrics.number_of_trades >= settings.walk_forward_min_sample_size
        and test_metrics.number_of_trades >= settings.walk_forward_min_sample_size // 2
    )
    generalizes = test_score > Decimal("0")
    not_train_only = test_score >= train_score * Decimal("0.5")

    promoted = sample_ok and generalizes and not_train_only and combined > Decimal("0")
    if not sample_ok:
        reason = "low_sample_size"
    elif not generalizes:
        reason = "test_period_not_profitable"
    elif not not_train_only:
        reason = "overfit_train_only"
    elif test_metrics.max_drawdown > Decimal("0.3"):
        reason = "high_drawdown"
    elif promoted:
        reason = "promoted"
    else:
        reason = "insufficient_combined_score"

    return WalkForwardEvaluation(
        train_metrics=train_metrics,
        test_metrics=test_metrics,
        combined_score=combined,
        promoted=promoted,
        reason=reason,
    )

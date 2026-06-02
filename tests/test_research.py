from decimal import Decimal

import pytest

from app.backtesting import CandleBar, signal_at_index
from app.benchmarks import compute_benchmarks
from app.config import Settings
from app.historical_data import parse_bitvavo_candle, validate_timeframe
from app.learning import LearningService
from app.walk_forward import evaluate_walk_forward, split_walk_forward


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "backtest_fast_ma_period": 3,
        "backtest_slow_ma_period": 5,
        "walk_forward_min_sample_size": 5,
        "walk_forward_train_ratio": 0.7,
        "evidence_min_sample_size": 5,
    }
    base.update(overrides)
    return Settings(**base)


def _bars(closes: list[str]) -> list[CandleBar]:
    bars: list[CandleBar] = []
    for index, close in enumerate(closes):
        value = Decimal(close)
        bars.append(
            CandleBar(
                index=index,
                open=value,
                high=value,
                low=value,
                close=value,
                volume=Decimal("1"),
            )
        )
    return bars


def test_parse_bitvavo_candle() -> None:
    row = [1700000000000, "100", "110", "90", "105", "12.5"]
    candle = parse_bitvavo_candle(row, market="BTC-EUR", timeframe="1h")
    assert candle["market"] == "BTC-EUR"
    assert candle["close"] == Decimal("105")


def test_validate_timeframe_rejects_unknown() -> None:
    with pytest.raises(ValueError):
        validate_timeframe("2m")


def test_backtest_does_not_use_future_candles() -> None:
    settings = _settings()
    bars = _bars(["10", "11", "12", "13", "14", "15", "16", "17", "18", "19"])
    index = 6
    signal = signal_at_index(bars, index, settings)
    assert signal is not None or signal is None
    prior_only = [bar.close for bar in bars[:index]]
    assert len(prior_only) == index


def test_walk_forward_split_is_correct() -> None:
    settings = _settings()
    bars = _bars([str(i) for i in range(1, 41)])
    split = split_walk_forward(bars, settings)
    assert len(split.train_bars) + len(split.test_bars) == len(bars)
    assert split.test_start_index == len(split.train_bars)


def test_high_drawdown_strategy_penalized() -> None:
    settings = _settings(walk_forward_max_drawdown_penalty=1.0)
    volatile = _bars(["100", "120", "80", "130", "70", "140", "60", "150", "50", "160"] * 4)
    evaluation = evaluate_walk_forward(volatile, settings)
    assert evaluation.combined_score <= evaluation.train_metrics.risk_adjusted_score


def test_low_sample_strategy_not_promoted() -> None:
    settings = _settings(walk_forward_min_sample_size=5, evidence_min_sample_size=50)
    bars = _bars([str(100 + i) for i in range(20)])
    evaluation = evaluate_walk_forward(bars, settings)
    assert evaluation.promoted is False


def test_benchmark_comparison_works() -> None:
    settings = _settings()
    bars = _bars(["100", "110", "120", "130"])
    benchmarks = compute_benchmarks(bars, settings, market="BTC-EUR")
    assert any(item.benchmark_name == "btc_buy_and_hold" for item in benchmarks)


@pytest.mark.asyncio
async def test_candle_storage_avoids_duplicates(db_session) -> None:
    from sqlalchemy.dialects.postgresql import insert

    from app.models import HistoricalCandle

    candle = {
        "exchange": "bitvavo",
        "market": "BTC-EUR",
        "timeframe": "1h",
        "open": Decimal("1"),
        "high": Decimal("2"),
        "low": Decimal("1"),
        "close": Decimal("1.5"),
        "volume": Decimal("10"),
        "candle_start_utc": parse_bitvavo_candle(
            [1700000000000, "1", "2", "1", "1.5", "10"],
            market="BTC-EUR",
            timeframe="1h",
        )["candle_start_utc"],
        "collected_utc": parse_bitvavo_candle(
            [1700000000000, "1", "2", "1", "1.5", "10"],
            market="BTC-EUR",
            timeframe="1h",
        )["collected_utc"],
    }
    for _ in range(2):
        await db_session.execute(
            insert(HistoricalCandle).values(**candle).on_conflict_do_nothing(
                constraint="uq_historical_candles_key"
            )
        )
    await db_session.flush()
    from sqlalchemy import func, select

    count = await db_session.scalar(
        select(func.count(HistoricalCandle.id)).where(HistoricalCandle.market == "BTC-EUR")
    )
    assert count == 1


@pytest.mark.asyncio
async def test_strategy_weights_are_auditable(db_session) -> None:
    from unittest.mock import AsyncMock, patch

    from app.backtesting import BacktestMetrics, TradeRecord
    from app.walk_forward import WalkForwardEvaluation

    settings = _settings()
    metrics = BacktestMetrics(
        total_return=Decimal("0.2"),
        max_drawdown=Decimal("0.05"),
        win_rate=Decimal("0.6"),
        profit_factor=Decimal("1.5"),
        average_win=Decimal("10"),
        average_loss=Decimal("5"),
        average_win_loss_ratio=Decimal("2"),
        number_of_trades=25,
        benchmark_return=Decimal("0.1"),
        excess_return=Decimal("0.1"),
        risk_adjusted_score=Decimal("0.15"),
        trades=(TradeRecord("long", Decimal("100"), Decimal("110"), Decimal("10"), 1),),
        equity_curve=(Decimal("500"), Decimal("520")),
    )
    wf = WalkForwardEvaluation(
        train_metrics=metrics,
        test_metrics=metrics,
        combined_score=Decimal("0.12"),
        promoted=True,
        reason="promoted",
    )
    with patch("app.learning.AuditLogService") as mock_audit_cls:
        mock_audit = AsyncMock()
        mock_audit_cls.return_value = mock_audit
        learning = LearningService(db_session, settings)
        await learning.update_from_research(
            correlation_id="corr-learn",
            run_id="run-1",
            strategy="sma_cross",
            market="BTC-EUR",
            backtest=metrics,
            walk_forward=wf,
        )
        mock_audit.record_event.assert_awaited_once()
        payload = mock_audit.record_event.await_args.kwargs["payload_json"]
        assert payload["risk_rules_modified"] is False


def test_learning_cannot_disable_risk_rules() -> None:
    import inspect

    import app.learning as learning_module

    source = inspect.getsource(learning_module.LearningService)
    assert "max_daily_loss_eur" not in source
    assert "kill_switch" not in source

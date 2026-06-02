from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import HistoricalCandle

STRATEGY_SMA_CROSS = "sma_cross"


@dataclass(frozen=True)
class CandleBar:
    index: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class TradeRecord:
    side: str
    entry_price: Decimal
    exit_price: Decimal | None
    pnl_eur: Decimal | None
    candle_index: int


@dataclass(frozen=True)
class BacktestMetrics:
    total_return: Decimal
    max_drawdown: Decimal
    win_rate: Decimal
    profit_factor: Decimal
    average_win: Decimal
    average_loss: Decimal
    average_win_loss_ratio: Decimal
    number_of_trades: int
    benchmark_return: Decimal
    excess_return: Decimal
    risk_adjusted_score: Decimal
    trades: tuple[TradeRecord, ...]
    equity_curve: tuple[Decimal, ...]


def candles_to_bars(candles: list[HistoricalCandle]) -> list[CandleBar]:
    return [
        CandleBar(
            index=index,
            open=Decimal(str(candle.open)),
            high=Decimal(str(candle.high)),
            low=Decimal(str(candle.low)),
            close=Decimal(str(candle.close)),
            volume=Decimal(str(candle.volume)),
        )
        for index, candle in enumerate(candles)
    ]


def sma(values: list[Decimal], period: int) -> Decimal | None:
    if len(values) < period:
        return None
    return sum(values[-period:]) / Decimal(period)


def signal_at_index(bars: list[CandleBar], index: int, settings: Settings) -> str | None:
    if index <= 0 or index >= len(bars):
        return None
    prior_closes = [bar.close for bar in bars[:index]]
    if len(prior_closes) < settings.backtest_slow_ma_period:
        return None
    fast = sma(prior_closes, settings.backtest_fast_ma_period)
    slow = sma(prior_closes, settings.backtest_slow_ma_period)
    if fast is None or slow is None:
        return None
    if fast > slow:
        return "buy"
    if fast < slow:
        return "sell"
    return None


def execution_price(side: str, base_price: Decimal, settings: Settings) -> Decimal:
    spread = base_price * Decimal(str(settings.backtest_spread_bps)) / Decimal("10000") / 2
    slip = base_price * Decimal(str(settings.backtest_slippage_bps)) / Decimal("10000")
    if side == "buy":
        return base_price + spread + slip
    return base_price - spread - slip


def buy_and_hold_return(bars: list[CandleBar]) -> Decimal:
    if len(bars) < 2:
        return Decimal("0")
    start = bars[0].open
    end = bars[-1].close
    if start <= 0:
        return Decimal("0")
    return (end - start) / start


def run_backtest(
    bars: list[CandleBar],
    settings: Settings,
    *,
    benchmark_return: Decimal | None = None,
) -> BacktestMetrics:
    cash = Decimal(str(settings.backtest_initial_eur))
    position_qty = Decimal("0")
    entry_price: Decimal | None = None
    entry_index = -1
    trades: list[TradeRecord] = []
    equity: list[Decimal] = []
    peak = cash
    max_drawdown = Decimal("0")
    fee_rate = Decimal(str(settings.backtest_fee_rate))

    for index in range(len(bars)):
        bar = bars[index]
        mark_value = cash + (position_qty * bar.close)
        equity.append(mark_value)
        if mark_value > peak:
            peak = mark_value
        if peak > 0:
            drawdown = (peak - mark_value) / peak
            if drawdown > max_drawdown:
                max_drawdown = drawdown

        desired = signal_at_index(bars, index, settings)
        if desired is None:
            continue

        if desired == "buy" and position_qty == 0:
            price = execution_price("buy", bar.open, settings)
            fee = cash * fee_rate
            spend = cash - fee
            if price <= 0 or spend <= 0:
                continue
            position_qty = spend / price
            cash = Decimal("0")
            entry_price = price
            entry_index = index
        elif desired == "sell" and position_qty > 0 and entry_price is not None:
            price = execution_price("sell", bar.open, settings)
            proceeds = position_qty * price
            fee = proceeds * fee_rate
            cash = proceeds - fee
            pnl = cash - (position_qty * entry_price)
            trades.append(
                TradeRecord(
                    side="long",
                    entry_price=entry_price,
                    exit_price=price,
                    pnl_eur=pnl,
                    candle_index=entry_index,
                )
            )
            position_qty = Decimal("0")
            entry_price = None

    if position_qty > 0 and entry_price is not None and bars:
        last = bars[-1]
        price = execution_price("sell", last.close, settings)
        proceeds = position_qty * price
        fee = proceeds * fee_rate
        cash = proceeds - fee
        pnl = cash - (position_qty * entry_price)
        trades.append(
            TradeRecord(
                side="long",
                entry_price=entry_price,
                exit_price=price,
                pnl_eur=pnl,
                candle_index=entry_index,
            )
        )
        position_qty = Decimal("0")

    final_equity = cash if position_qty == 0 else equity[-1] if equity else cash
    initial = Decimal(str(settings.backtest_initial_eur))
    total_return = (final_equity - initial) / initial if initial > 0 else Decimal("0")

    wins = [t for t in trades if t.pnl_eur is not None and t.pnl_eur > 0]
    losses = [t for t in trades if t.pnl_eur is not None and t.pnl_eur <= 0]
    win_rate = Decimal(len(wins)) / Decimal(len(trades)) if trades else Decimal("0")
    gross_win = sum((t.pnl_eur for t in wins if t.pnl_eur is not None), Decimal("0"))
    gross_loss = abs(sum((t.pnl_eur for t in losses if t.pnl_eur is not None), Decimal("0")))
    profit_factor = gross_win / gross_loss if gross_loss > 0 else gross_win
    average_win = gross_win / Decimal(len(wins)) if wins else Decimal("0")
    average_loss = gross_loss / Decimal(len(losses)) if losses else Decimal("0")
    avg_ratio = average_win / average_loss if average_loss > 0 else Decimal("0")

    bench = benchmark_return if benchmark_return is not None else buy_and_hold_return(bars)
    excess = total_return - bench
    risk_adjusted = total_return - max_drawdown

    return BacktestMetrics(
        total_return=total_return,
        max_drawdown=max_drawdown,
        win_rate=win_rate,
        profit_factor=profit_factor,
        average_win=average_win,
        average_loss=average_loss,
        average_win_loss_ratio=avg_ratio,
        number_of_trades=len(trades),
        benchmark_return=bench,
        excess_return=excess,
        risk_adjusted_score=risk_adjusted,
        trades=tuple(trades),
        equity_curve=tuple(equity),
    )

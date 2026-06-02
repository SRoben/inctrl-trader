"""Compute event impacts from stored OHLCV candles — no fabricated returns."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.historical_data import validate_timeframe
from app.models import HistoricalCandle

BOOTSTRAP_TIMEFRAMES: tuple[str, ...] = ("1d", "4h", "1h")


@dataclass(frozen=True)
class ImpactCalculationResult:
    asset: str
    timeframe: str | None
    baseline_candle_start: datetime | None
    return_1d: Decimal | None
    return_7d: Decimal | None
    return_30d: Decimal | None
    drawdown: Decimal | None
    volatility_change: Decimal | None
    calculated: bool
    explanation: str

    def to_impact_dict(self) -> dict | None:
        if not self.calculated:
            return None
        return {
            "asset": self.asset,
            "return_1d": self.return_1d,
            "return_7d": self.return_7d,
            "return_30d": self.return_30d,
            "drawdown": self.drawdown,
            "volatility_change": self.volatility_change,
        }


def calculate_impact_from_candles(
    candles: list[HistoricalCandle],
    *,
    asset: str,
    event_timestamp: datetime,
    preferred_timeframes: tuple[str, ...] = BOOTSTRAP_TIMEFRAMES,
) -> ImpactCalculationResult:
    """Derive returns and drawdown from candles at or before the event timestamp."""
    if not candles:
        return _unavailable(
            asset,
            explanation="No stored candles for asset; import OHLCV before bootstrap.",
        )

    sorted_candles = sorted(candles, key=lambda row: row.candle_start_utc)
    for timeframe in preferred_timeframes:
        try:
            validate_timeframe(timeframe)
        except ValueError:
            continue
        series = [row for row in sorted_candles if row.timeframe == timeframe]
        if not series:
            continue
        result = _calculate_for_series(
            series,
            asset=asset,
            event_timestamp=event_timestamp,
            timeframe=timeframe,
        )
        if result.calculated:
            return result

    return _unavailable(
        asset,
        explanation=(
            f"No usable candles at event time for {asset} "
            f"(tried: {', '.join(preferred_timeframes)})."
        ),
    )


def _calculate_for_series(
    series: list[HistoricalCandle],
    *,
    asset: str,
    event_timestamp: datetime,
    timeframe: str,
) -> ImpactCalculationResult:
    baseline_idx = _baseline_index(series, event_timestamp)
    if baseline_idx is None:
        return _unavailable(
            asset,
            explanation=(
                f"No {timeframe} candle on or before event time for {asset}."
            ),
        )

    baseline = series[baseline_idx]
    base_close = baseline.close
    if base_close <= 0:
        return _unavailable(asset, explanation="Baseline candle close is non-positive.")

    offsets = _horizon_offsets(timeframe)
    return_1d = _return_at_offset(series, baseline_idx, base_close, offsets["1d"])
    return_7d = _return_at_offset(series, baseline_idx, base_close, offsets["7d"])
    return_30d = _return_at_offset(series, baseline_idx, base_close, offsets["30d"])
    drawdown = _max_drawdown_after(series, baseline_idx, base_close, offsets["30d"])
    vol_change = _volatility_change(series, baseline_idx, offsets["7d"])

    if return_1d is None and return_7d is None and return_30d is None:
        return _unavailable(
            asset,
            explanation=(
                f"Insufficient post-event {timeframe} candles for {asset} "
                f"(baseline {baseline.candle_start_utc.isoformat()})."
            ),
        )

    return ImpactCalculationResult(
        asset=asset,
        timeframe=timeframe,
        baseline_candle_start=baseline.candle_start_utc,
        return_1d=return_1d,
        return_7d=return_7d,
        return_30d=return_30d,
        drawdown=drawdown,
        volatility_change=vol_change,
        calculated=True,
        explanation=(
            f"Calculated from {timeframe} candles; baseline "
            f"{baseline.candle_start_utc.isoformat()} close {base_close}."
        ),
    )


def _baseline_index(series: list[HistoricalCandle], event_timestamp: datetime) -> int | None:
    baseline: int | None = None
    for index, candle in enumerate(series):
        if candle.candle_start_utc <= event_timestamp:
            baseline = index
        else:
            break
    return baseline


def _horizon_offsets(timeframe: str) -> dict[str, int]:
    if timeframe == "1d":
        return {"1d": 1, "7d": 7, "30d": 30}
    if timeframe == "4h":
        return {"1d": 6, "7d": 42, "30d": 180}
    if timeframe == "1h":
        return {"1d": 24, "7d": 168, "30d": 720}
    if timeframe == "15m":
        return {"1d": 96, "7d": 672, "30d": 2880}
    if timeframe == "5m":
        return {"1d": 288, "7d": 2016, "30d": 8640}
    raise ValueError(f"unsupported timeframe: {timeframe}")


def _return_at_offset(
    series: list[HistoricalCandle],
    baseline_idx: int,
    base_close: Decimal,
    offset: int,
) -> Decimal | None:
    target_idx = baseline_idx + offset
    if target_idx >= len(series):
        return None
    close = series[target_idx].close
    if close <= 0:
        return None
    pct = ((close - base_close) / base_close) * Decimal("100")
    return pct.quantize(Decimal("0.000001"))


def _max_drawdown_after(
    series: list[HistoricalCandle],
    baseline_idx: int,
    base_close: Decimal,
    horizon_offset: int,
) -> Decimal | None:
    end_idx = min(len(series) - 1, baseline_idx + horizon_offset)
    if end_idx <= baseline_idx:
        return None

    peak = base_close
    max_drawdown = Decimal("0")
    for index in range(baseline_idx + 1, end_idx + 1):
        candle = series[index]
        peak = max(peak, candle.high)
        if peak <= 0:
            continue
        trough_drawdown = ((candle.low - peak) / peak) * Decimal("100")
        if trough_drawdown < max_drawdown:
            max_drawdown = trough_drawdown

    if max_drawdown == 0 and end_idx == baseline_idx:
        return None
    return max_drawdown.quantize(Decimal("0.000001"))


def _volatility_change(
    series: list[HistoricalCandle],
    baseline_idx: int,
    window_offset: int,
) -> Decimal | None:
    pre_start = max(0, baseline_idx - window_offset)
    pre = series[pre_start:baseline_idx]
    post_end = min(len(series), baseline_idx + 1 + window_offset)
    post = series[baseline_idx + 1 : post_end]
    if len(pre) < 3 or len(post) < 3:
        return None

    pre_vol = _close_return_std(pre)
    post_vol = _close_return_std(post)
    if pre_vol is None or post_vol is None:
        return None
    return (post_vol - pre_vol).quantize(Decimal("0.000001"))


def _close_return_std(candles: list[HistoricalCandle]) -> Decimal | None:
    returns: list[Decimal] = []
    for previous, current in zip(candles, candles[1:]):
        if previous.close <= 0:
            continue
        returns.append(((current.close - previous.close) / previous.close) * Decimal("100"))
    if len(returns) < 2:
        return None
    mean = sum(returns, Decimal("0")) / Decimal(len(returns))
    variance = sum((value - mean) ** 2 for value in returns) / Decimal(len(returns))
    if variance <= 0:
        return Decimal("0")
    return variance.sqrt()


def _unavailable(asset: str, *, explanation: str) -> ImpactCalculationResult:
    return ImpactCalculationResult(
        asset=asset,
        timeframe=None,
        baseline_candle_start=None,
        return_1d=None,
        return_7d=None,
        return_30d=None,
        drawdown=None,
        volatility_change=None,
        calculated=False,
        explanation=explanation,
    )

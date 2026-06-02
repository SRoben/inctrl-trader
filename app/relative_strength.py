from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import HistoricalCandle


@dataclass(frozen=True)
class RelativeStrengthResult:
    market: str
    score: Decimal
    asset_return: Decimal
    benchmark_return: Decimal
    explanation: str


class RelativeStrengthEngine:
    """Measure asset performance relative to benchmark over a lookback window."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def compute(
        self,
        market: str,
        asset_candles: list[HistoricalCandle],
        benchmark_candles: list[HistoricalCandle],
    ) -> RelativeStrengthResult:
        lookback = self._settings.alpha_relative_strength_lookback
        asset_return = self._period_return(asset_candles, lookback)
        benchmark_return = self._period_return(benchmark_candles, lookback)

        if benchmark_return == 0:
            score = Decimal("50") if asset_return >= 0 else Decimal("30")
            explanation = (
                f"{market} return {asset_return:.2%} vs flat benchmark; "
                "neutral relative strength assigned."
            )
            return RelativeStrengthResult(
                market=market,
                score=score,
                asset_return=asset_return,
                benchmark_return=benchmark_return,
                explanation=explanation,
            )

        ratio = asset_return / benchmark_return
        normalized = max(Decimal("0"), min(Decimal("100"), (ratio * Decimal("50")) + Decimal("25")))
        direction = "outperforming" if ratio > 1 else "underperforming"
        explanation = (
            f"{market} is {direction} {self._settings.alpha_benchmark_market} "
            f"({asset_return:.2%} vs {benchmark_return:.2%} over {lookback} bars)."
        )
        return RelativeStrengthResult(
            market=market,
            score=normalized,
            asset_return=asset_return,
            benchmark_return=benchmark_return,
            explanation=explanation,
        )

    @staticmethod
    def _period_return(candles: list[HistoricalCandle], lookback: int) -> Decimal:
        if len(candles) < 2:
            return Decimal("0")
        window = candles[-min(lookback, len(candles)) :]
        start = window[0].close
        end = window[-1].close
        if start <= 0:
            return Decimal("0")
        return (end - start) / start

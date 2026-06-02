from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import HistoricalCandle


@dataclass(frozen=True)
class CatalystResult:
    score: Decimal
    volume_spike: bool
    breakout: bool
    explanation: str


class CatalystScoringEngine:
    """Score deterministic catalysts: volume spikes and price breakouts."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def score(self, market: str, candles: list[HistoricalCandle]) -> CatalystResult:
        if len(candles) < self._settings.alpha_catalyst_breakout_lookback + 1:
            return CatalystResult(
                score=Decimal("30"),
                volume_spike=False,
                breakout=False,
                explanation=f"{market}: insufficient candle history for catalyst scoring.",
            )

        lookback = self._settings.alpha_catalyst_breakout_lookback
        recent = candles[-1]
        prior = candles[-(lookback + 1) : -1]

        avg_volume = sum(c.volume for c in prior) / Decimal(len(prior))
        spike_ratio = Decimal(str(self._settings.alpha_catalyst_volume_spike_ratio))
        volume_spike = avg_volume > 0 and recent.volume >= avg_volume * spike_ratio

        prior_high = max(c.high for c in prior)
        breakout = recent.close > prior_high

        components = Decimal("40")
        reasons: list[str] = []
        if volume_spike:
            components += Decimal("30")
            reasons.append("volume spike")
        if breakout:
            components += Decimal("30")
            reasons.append("price breakout")

        if not reasons:
            explanation = f"{market}: no volume spike or breakout detected."
        else:
            explanation = f"{market}: catalyst detected ({', '.join(reasons)})."

        return CatalystResult(
            score=min(Decimal("100"), components),
            volume_spike=volume_spike,
            breakout=breakout,
            explanation=explanation,
        )

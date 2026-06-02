from dataclasses import dataclass
from decimal import Decimal

from app.asset_tiering import AssetTier
from app.config import Settings
from app.models import HistoricalCandle, MarketSnapshot


@dataclass(frozen=True)
class RugRiskResult:
    score: Decimal
    blocked: bool
    reasons: tuple[str, ...]
    explanation: str


class RugRiskService:
    """Block assets with elevated rug / liquidity collapse risk."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def assess(
        self,
        market: str,
        tier: AssetTier,
        snapshot: MarketSnapshot | None,
        candles: list[HistoricalCandle],
    ) -> RugRiskResult:
        score = Decimal("0")
        reasons: list[str] = []

        if tier.tier >= 4:
            score += Decimal("40")
            reasons.append("illiquid tier")

        if snapshot is None:
            score += Decimal("30")
            reasons.append("missing market snapshot")
        else:
            if snapshot.spread_bps > Decimal(str(self._settings.max_spread_bps)):
                score += Decimal("25")
                reasons.append("spread exceeds max")
            if snapshot.volume_24h is not None and snapshot.volume_24h < Decimal(
                str(self._settings.alpha_min_volume_24h_eur)
            ):
                score += Decimal("30")
                reasons.append("low 24h volume")

        wick_score = self._wick_risk(candles)
        score += wick_score
        if wick_score >= Decimal("20"):
            reasons.append("extreme wick activity")

        if tier.tier == 3:
            score += Decimal("10")

        score = min(Decimal("100"), score)
        blocked = score >= Decimal(str(self._settings.alpha_rug_risk_block_threshold))

        if blocked:
            explanation = (
                f"{market} blocked: rug risk {score:.0f}/100 "
                f"({'; '.join(reasons) or 'elevated composite risk'})."
            )
        else:
            explanation = f"{market} rug risk {score:.0f}/100 — within acceptable bounds."

        return RugRiskResult(
            score=score,
            blocked=blocked,
            reasons=tuple(reasons),
            explanation=explanation,
        )

    @staticmethod
    def _wick_risk(candles: list[HistoricalCandle]) -> Decimal:
        if len(candles) < 5:
            return Decimal("0")
        recent = candles[-5:]
        extreme = Decimal("0")
        for candle in recent:
            if candle.close <= 0:
                continue
            wick_ratio = (candle.high - candle.low) / candle.close
            if wick_ratio > Decimal("0.15"):
                extreme += Decimal("5")
        return min(Decimal("30"), extreme)

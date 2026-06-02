import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.config import Settings
from app.models import HistoricalCandle

REGIME_TAGS = frozenset({
    "bull",
    "bear",
    "sideways",
    "risk_on",
    "risk_off",
    "high_volatility",
    "low_volatility",
    "panic",
    "recovery",
})


@dataclass(frozen=True)
class RegimeDetection:
    regime: str
    confidence: Decimal
    observed_utc: datetime
    insufficient_data: bool
    tags: tuple[str, ...]
    return_pct: Decimal
    volatility: Decimal
    opportunity_multiplier: Decimal
    explanation: str

    @property
    def primary(self) -> str:
        return self.regime


class MarketRegimeDetector:
    """Classify market regime from snapshots, candles, trends, and drawdown."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def detect(
        self,
        btc_candles: list[HistoricalCandle],
        *,
        eth_candles: list[HistoricalCandle] | None = None,
        basket_candles: list[HistoricalCandle] | None = None,
        drawdown_pct: Decimal = Decimal("0"),
        macro_risk_off: bool = False,
        observed_utc: datetime | None = None,
    ) -> RegimeDetection:
        observed_utc = observed_utc or datetime.now(UTC)
        min_candles = self._settings.regime_min_candles

        if len(btc_candles) < min_candles:
            mult = Decimal(str(self._settings.regime_insufficient_data_multiplier))
            return RegimeDetection(
                regime="insufficient_data",
                confidence=Decimal("0.2"),
                observed_utc=observed_utc,
                insufficient_data=True,
                tags=("risk_off",),
                return_pct=Decimal("0"),
                volatility=Decimal("0"),
                opportunity_multiplier=mult,
                explanation=(
                    f"Insufficient candle history ({len(btc_candles)}/{min_candles}); "
                    "reducing risk until data is available."
                ),
            )

        lookback = self._settings.regime_lookback_bars
        window = btc_candles[-min(lookback, len(btc_candles)) :]
        returns = self._log_returns(window)
        total_return = self._total_return(window)
        volatility = self._volatility(returns)

        bull_thr = Decimal(str(self._settings.regime_bull_return_threshold))
        bear_thr = Decimal(str(self._settings.regime_bear_return_threshold))
        sideways_thr = Decimal(str(self._settings.regime_sideways_abs_return))
        high_vol_thr = Decimal(str(self._settings.regime_high_volatility_threshold))
        low_vol_thr = Decimal(str(self._settings.regime_low_volatility_threshold))
        panic_thr = Decimal(str(self._settings.regime_panic_drawdown_threshold))
        recovery_thr = Decimal(str(self._settings.regime_recovery_bounce_threshold))

        if total_return >= bull_thr:
            regime = "bull"
        elif total_return <= bear_thr:
            regime = "bear"
        elif abs(total_return) <= sideways_thr:
            regime = "sideways"
        elif total_return > 0:
            regime = "bull"
        else:
            regime = "bear"

        tags: list[str] = []
        if volatility >= Decimal(str(high_vol_thr)):
            tags.append("high_volatility")
        elif volatility <= Decimal(str(low_vol_thr)):
            tags.append("low_volatility")

        if drawdown_pct >= panic_thr or (
            regime == "bear" and volatility >= Decimal(str(high_vol_thr))
        ):
            tags.append("panic")
        elif regime == "bull" and total_return >= recovery_thr and drawdown_pct > Decimal("0.02"):
            tags.append("recovery")

        eth_return = self._total_return(eth_candles[-lookback:]) if eth_candles else total_return
        if regime in {"bull", "sideways"} and eth_return > Decimal("0") and not macro_risk_off:
            if "high_volatility" not in tags and "panic" not in tags:
                tags.append("risk_on")
        if regime == "bear" or macro_risk_off or "panic" in tags or "high_volatility" in tags:
            tags.append("risk_off")

        confidence = self._confidence(len(btc_candles), min_candles, volatility)
        multiplier = self._multiplier(regime, tags)

        basket_note = ""
        if basket_candles:
            basket_return = self._total_return(basket_candles[-lookback:])
            basket_note = f", basket return {basket_return:.2%}"

        explanation = (
            f"Regime {regime} (BTC return {total_return:.2%}, ETH {eth_return:.2%}"
            f"{basket_note}, vol {volatility:.2%}, drawdown {drawdown_pct:.2%}); "
            f"tags={','.join(tags)}; confidence {confidence:.2f}; "
            f"multiplier {multiplier:.2f}."
        )
        return RegimeDetection(
            regime=regime,
            confidence=confidence,
            observed_utc=observed_utc,
            insufficient_data=False,
            tags=tuple(tags),
            return_pct=total_return,
            volatility=volatility,
            opportunity_multiplier=multiplier,
            explanation=explanation,
        )

    def _multiplier(self, regime: str, tags: list[str]) -> Decimal:
        if "panic" in tags or "risk_off" in tags:
            return Decimal(str(self._settings.regime_risk_off_opportunity_multiplier))
        if regime == "bear":
            return Decimal("0.60")
        if regime == "sideways":
            return Decimal("0.85")
        if regime == "bull" and "risk_on" in tags:
            return Decimal("1.0")
        return Decimal("0.90")

    @staticmethod
    def _confidence(candle_count: int, min_candles: int, volatility: Decimal) -> Decimal:
        data_factor = min(Decimal("1"), Decimal(str(candle_count)) / Decimal(str(min_candles * 2)))
        vol_penalty = min(Decimal("0.3"), volatility * Decimal("5"))
        return max(Decimal("0.1"), min(Decimal("1"), data_factor - vol_penalty))

    @staticmethod
    def _total_return(candles: list[HistoricalCandle]) -> Decimal:
        if len(candles) < 2:
            return Decimal("0")
        start = candles[0].close
        end = candles[-1].close
        if start <= 0:
            return Decimal("0")
        return (end - start) / start

    @staticmethod
    def _log_returns(candles: list[HistoricalCandle]) -> list[float]:
        returns: list[float] = []
        for index in range(1, len(candles)):
            prev = float(candles[index - 1].close)
            curr = float(candles[index].close)
            if prev > 0 and curr > 0:
                returns.append(math.log(curr / prev))
        return returns

    @staticmethod
    def _volatility(returns: list[float]) -> Decimal:
        if len(returns) < 2:
            return Decimal("0")
        mean = sum(returns) / len(returns)
        variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
        return Decimal(str(math.sqrt(variance)))

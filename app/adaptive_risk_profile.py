from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.drawdown_protection import DrawdownStatus
from app.macro_context import MacroContext
from app.market_regime import RegimeDetection

RISK_TIERS = frozenset({
    "survival",
    "growth",
    "acceleration",
    "protection",
    "preservation",
})


@dataclass(frozen=True)
class RiskProfile:
    risk_tier: str
    tier: str
    position_scale: Decimal
    max_position_percent: Decimal
    max_daily_loss_percent: Decimal
    max_weekly_loss_percent: Decimal
    max_open_positions: int
    aggression_level: Decimal
    conviction_adjustment: Decimal
    max_open_positions_scale: Decimal
    explanation: str


class AdaptiveRiskProfileService:
    """Adaptive risk tier based on account size, regime, macro, and drawdown."""

    TIER_SCALES = {
        "survival": Decimal("0.50"),
        "growth": Decimal("0.75"),
        "acceleration": Decimal("1.00"),
        "protection": Decimal("0.35"),
        "preservation": Decimal("0.20"),
    }

    AGGRESSION = {
        "survival": Decimal("0.40"),
        "growth": Decimal("0.60"),
        "acceleration": Decimal("0.85"),
        "protection": Decimal("0.25"),
        "preservation": Decimal("0.10"),
    }

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def resolve(
        self,
        regime: RegimeDetection,
        macro: MacroContext,
        drawdown: DrawdownStatus,
        *,
        portfolio_value: Decimal,
        consecutive_losses: int = 0,
        volatility: Decimal | None = None,
    ) -> RiskProfile:
        tier = self._settings.risk_profile_default
        small = Decimal(str(self._settings.risk_small_account_eur))
        large = Decimal(str(self._settings.risk_large_account_eur))

        if drawdown.block_new_entries or drawdown.drawdown_pct >= Decimal(
            str(self._settings.drawdown_protection_max_pct)
        ):
            tier = "preservation"
        elif drawdown.drawdown_pct >= Decimal(str(self._settings.drawdown_protection_start_pct)):
            tier = "protection"
        elif macro.risk_off or "risk_off" in regime.tags or regime.insufficient_data:
            tier = "survival"
        elif regime.regime == "bull" and "risk_on" in regime.tags:
            tier = "acceleration"
        elif regime.regime in {"bull", "sideways"}:
            tier = "growth"

        if consecutive_losses >= self._settings.max_consecutive_losses // 2:
            tier = "survival" if tier == "acceleration" else tier

        scale = self.TIER_SCALES.get(tier, Decimal("0.50"))
        scale = min(scale, drawdown.position_scale)

        aggression = self.AGGRESSION.get(tier, Decimal("0.40"))
        if portfolio_value <= small and tier in {"survival", "growth", "acceleration"}:
            aggression = min(Decimal("0.75"), aggression + Decimal("0.15"))
        elif portfolio_value >= large:
            aggression = max(Decimal("0.20"), aggression - Decimal("0.20"))
            scale = min(scale, Decimal("0.70"))

        if volatility is not None and volatility > Decimal(
            str(self._settings.regime_high_volatility_threshold)
        ):
            if regime.regime == "bull" and "risk_on" in regime.tags:
                explanation_vol = "high vol in bull/risk_on — aggression capped not removed"
                aggression = min(aggression, Decimal("0.70"))
            else:
                explanation_vol = "high vol outside bull — reducing aggression"
                aggression = max(Decimal("0.15"), aggression - Decimal("0.20"))
                scale = min(scale, Decimal("0.60"))
        else:
            explanation_vol = "volatility within normal band"

        max_positions = max(
            1,
            int(self._settings.max_open_positions * float(scale)),
        )
        max_pos_pct = Decimal(str(self._settings.position_sizing_max_single_pct)) * scale
        daily_loss_pct = (
            Decimal(str(self._settings.max_daily_loss_eur)) / portfolio_value
            if portfolio_value > 0
            else Decimal("0")
        )
        weekly_loss_pct = (
            Decimal(str(self._settings.max_weekly_loss_eur)) / portfolio_value
            if portfolio_value > 0
            else Decimal("0")
        )

        conviction_adj = Decimal("5") if tier == "acceleration" else Decimal("-5")
        if tier in {"protection", "preservation"}:
            conviction_adj = Decimal("-15")

        explanation = (
            f"Risk tier '{tier}' for €{portfolio_value:.2f} portfolio: "
            f"aggression {aggression:.2f}, max position {max_pos_pct:.1%}, "
            f"regime={regime.regime}, drawdown={drawdown.drawdown_pct:.2%}, "
            f"macro_risk_off={macro.risk_off}. {explanation_vol}."
        )
        return RiskProfile(
            risk_tier=tier,
            tier=tier,
            position_scale=scale,
            max_position_percent=max_pos_pct,
            max_daily_loss_percent=daily_loss_pct,
            max_weekly_loss_percent=weekly_loss_pct,
            max_open_positions=max_positions,
            aggression_level=aggression,
            conviction_adjustment=conviction_adj,
            max_open_positions_scale=scale,
            explanation=explanation,
        )

from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import MarketSnapshot


@dataclass(frozen=True)
class AssetTier:
    market: str
    tier: int
    label: str


class AssetTieringService:
    """Classify assets by liquidity and survival priority for FI objective."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._tier_1 = set(settings.alpha_tier_1_markets_list)
        self._tier_2 = set(settings.alpha_tier_2_markets_list)

    def classify(self, market: str, snapshot: MarketSnapshot | None = None) -> AssetTier:
        if market in self._tier_1:
            return AssetTier(market=market, tier=1, label="core")
        if market in self._tier_2:
            return AssetTier(market=market, tier=2, label="growth")
        tier = 3
        label = "satellite"
        if snapshot and snapshot.volume_24h is not None:
            if snapshot.volume_24h < Decimal(str(self._settings.alpha_min_volume_24h_eur)):
                tier = 4
                label = "illiquid"
        return AssetTier(market=market, tier=tier, label=label)

    def survival_multiplier(self, tier: AssetTier) -> Decimal:
        multipliers = {
            1: Decimal("1.0"),
            2: Decimal("0.85"),
            3: Decimal("0.65"),
            4: Decimal("0.40"),
        }
        return multipliers.get(tier.tier, Decimal("0.50"))

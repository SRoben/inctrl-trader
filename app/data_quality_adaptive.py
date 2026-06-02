"""Adaptive per-market data quality thresholds by tier and peer liquidity."""

from dataclasses import dataclass
from decimal import Decimal

from app.asset_tiering import AssetTier, AssetTieringService
from app.config import Settings
from app.market_volume import volume_24h_eur
from app.models import MarketSnapshot


@dataclass(frozen=True)
class AdaptiveQualityThresholds:
    market: str
    min_volume_24h_eur: Decimal
    max_spread_bps: Decimal
    tier: int
    peer_median_volume_eur: Decimal | None
    explanation: str


def peer_median_volume_eur(
    snapshots: dict[str, MarketSnapshot],
    *,
    markets: list[str] | None = None,
) -> Decimal | None:
    volumes: list[Decimal] = []
    for market in markets or list(snapshots.keys()):
        snapshot = snapshots.get(market)
        if snapshot is None:
            continue
        vol = volume_24h_eur(snapshot)
        if vol is not None and vol > 0:
            volumes.append(vol)
    if not volumes:
        return None
    volumes.sort()
    mid = len(volumes) // 2
    if len(volumes) % 2 == 1:
        return volumes[mid]
    return (volumes[mid - 1] + volumes[mid]) / Decimal("2")


def compute_adaptive_thresholds(
    settings: Settings,
    *,
    market: str,
    snapshot: MarketSnapshot | None,
    tier: AssetTier,
    peer_median: Decimal | None,
) -> AdaptiveQualityThresholds:
    tier_floors = {
        1: Decimal(str(settings.data_quality_volume_tier1_min_eur)),
        2: Decimal(str(settings.data_quality_volume_tier2_min_eur)),
        3: Decimal(str(settings.data_quality_volume_tier3_min_eur)),
        4: Decimal(str(settings.data_quality_volume_tier4_min_eur)),
    }
    tier_spreads = {
        1: Decimal(str(settings.data_quality_spread_tier1_bps)),
        2: Decimal(str(settings.data_quality_spread_tier2_bps)),
        3: Decimal(str(settings.data_quality_spread_tier3_bps)),
        4: Decimal(str(settings.data_quality_spread_tier4_bps)),
    }

    floor = tier_floors.get(tier.tier, Decimal(str(settings.data_quality_min_volume_24h_eur)))
    min_volume = floor

    if peer_median is not None and peer_median > 0:
        peer_ratio = Decimal(str(settings.data_quality_volume_peer_ratio))
        peer_floor = peer_median * peer_ratio
        min_volume = max(floor, peer_floor)

    global_cap = Decimal(str(settings.data_quality_min_volume_24h_eur))
    min_volume = max(min_volume, global_cap)

    if settings.data_quality_adaptive_spread_enabled:
        tier_spread = tier_spreads.get(tier.tier, Decimal(str(settings.max_spread_bps)))
        max_spread = min(Decimal(str(settings.max_spread_bps)), tier_spread)
    else:
        max_spread = Decimal(str(settings.max_spread_bps))

    vol_display = volume_24h_eur(snapshot) if snapshot else None
    explanation = (
        f"{market} tier {tier.tier} ({tier.label}): min volume €{min_volume:,.0f}, "
        f"max spread {max_spread:.0f} bps"
    )
    if peer_median is not None:
        explanation += f"; peer median volume €{peer_median:,.0f}."
    if vol_display is not None:
        explanation += f" Observed volume €{vol_display:,.0f}."

    return AdaptiveQualityThresholds(
        market=market,
        min_volume_24h_eur=min_volume,
        max_spread_bps=max_spread,
        tier=tier.tier,
        peer_median_volume_eur=peer_median,
        explanation=explanation,
    )


def build_threshold_map(
    settings: Settings,
    snapshots: dict[str, MarketSnapshot],
    *,
    whitelist: list[str],
) -> dict[str, AdaptiveQualityThresholds]:
    tiering = AssetTieringService(settings)
    peer_median = peer_median_volume_eur(snapshots, markets=whitelist)
    thresholds: dict[str, AdaptiveQualityThresholds] = {}
    for market in whitelist:
        snapshot = snapshots.get(market)
        tier = tiering.classify(market, snapshot)
        thresholds[market] = compute_adaptive_thresholds(
            settings,
            market=market,
            snapshot=snapshot,
            tier=tier,
            peer_median=peer_median,
        )
    return thresholds

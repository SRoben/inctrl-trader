from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class AssetUniverse:
    markets: tuple[str, ...]
    excluded_stablecoins: tuple[str, ...]


def build_asset_universe(settings: Settings) -> AssetUniverse:
    stablecoins = {symbol.upper() for symbol in settings.stablecoin_symbols_list}
    markets: list[str] = []

    for market in settings.asset_whitelist_list:
        base = market.split("-")[0].upper()
        if base in stablecoins:
            continue
        if not market.endswith("-EUR"):
            continue
        markets.append(market)

    return AssetUniverse(
        markets=tuple(sorted(set(markets))),
        excluded_stablecoins=tuple(sorted(stablecoins)),
    )


def is_market_allowed(market: str, universe: AssetUniverse) -> bool:
    return market in universe.markets

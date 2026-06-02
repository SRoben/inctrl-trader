from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import MarketSnapshot


@dataclass(frozen=True)
class LiquidityGuardResult:
    ok: bool
    reason: str
    market: str | None = None


def check_liquidity(snapshot: MarketSnapshot, settings: Settings) -> LiquidityGuardResult:
    if Decimal(snapshot.spread_bps) > Decimal(str(settings.max_spread_bps)):
        return LiquidityGuardResult(
            ok=False,
            reason="high_spread",
            market=snapshot.market,
        )
    return LiquidityGuardResult(ok=True, reason="ok", market=snapshot.market)

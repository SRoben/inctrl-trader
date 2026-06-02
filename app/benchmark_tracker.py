"""Track paper portfolio benchmarks vs buy-and-hold references."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.historical_data import fetch_stored_candles
from app.market_data import get_latest_snapshots
from app.models import BenchmarkTrackingSnapshot
from app.portfolio import get_portfolio_state


@dataclass(frozen=True)
class BenchmarkPoint:
    benchmark_name: str
    market: str | None
    return_pct: Decimal
    start_value_eur: Decimal
    end_value_eur: Decimal
    explanation: str


class BenchmarkTracker:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def compute_all(self, *, persist: bool = True) -> list[BenchmarkPoint]:
        initial = Decimal(str(self._settings.paper_initial_eur))
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )
        strategy_return = (
            (portfolio.total_value_eur - initial) / initial
            if initial > 0
            else Decimal("0")
        )

        points: list[BenchmarkPoint] = [
            BenchmarkPoint(
                benchmark_name="cash",
                market=None,
                return_pct=Decimal("0"),
                start_value_eur=initial,
                end_value_eur=initial,
                explanation="Cash benchmark — zero return.",
            ),
            BenchmarkPoint(
                benchmark_name="paper_strategy",
                market=None,
                return_pct=strategy_return,
                start_value_eur=initial,
                end_value_eur=portfolio.total_value_eur,
                explanation="Paper portfolio total return.",
            ),
        ]

        for market, name in (
            (self._settings.alpha_benchmark_market, "btc_buy_and_hold"),
            ("ETH-EUR", "eth_buy_and_hold"),
        ):
            ret = await self._buy_and_hold_return(market, initial)
            points.append(
                BenchmarkPoint(
                    benchmark_name=name,
                    market=market,
                    return_pct=ret,
                    start_value_eur=initial,
                    end_value_eur=initial * (Decimal("1") + ret),
                    explanation=f"Buy-and-hold {market} over stored candle window.",
                )
            )

        basket_ret = await self._equal_weight_basket_return(initial)
        points.append(
            BenchmarkPoint(
                benchmark_name="equal_weight_whitelist_basket",
                market=None,
                return_pct=basket_ret,
                start_value_eur=initial,
                end_value_eur=initial * (Decimal("1") + basket_ret),
                explanation="Equal-weight whitelist basket buy-and-hold proxy.",
            )
        )

        if persist:
            now = datetime.now(UTC)
            for point in points:
                self._session.add(
                    BenchmarkTrackingSnapshot(
                        benchmark_name=point.benchmark_name,
                        market=point.market,
                        return_pct=point.return_pct,
                        start_value_eur=point.start_value_eur,
                        end_value_eur=point.end_value_eur,
                        metrics_json={"explanation": point.explanation},
                        observed_utc=now,
                    )
                )
            await self._session.flush()
        return points

    async def _buy_and_hold_return(self, market: str, initial: Decimal) -> Decimal:
        candles = await fetch_stored_candles(
            self._session,
            market=market,
            timeframe=self._settings.alpha_timeframe,
        )
        if len(candles) < 2:
            return Decimal("0")
        start = candles[0].close
        end = candles[-1].close
        if start <= 0:
            return Decimal("0")
        return (end - start) / start

    async def _equal_weight_basket_return(self, initial: Decimal) -> Decimal:
        markets = self._settings.asset_whitelist_list
        if not markets:
            return Decimal("0")
        returns: list[Decimal] = []
        for market in markets:
            ret = await self._buy_and_hold_return(market, initial)
            returns.append(ret)
        return sum(returns, Decimal("0")) / Decimal(len(returns))

    @staticmethod
    def to_dict_list(points: list[BenchmarkPoint]) -> list[dict]:
        return [
            {
                "benchmark_name": p.benchmark_name,
                "market": p.market,
                "return_pct": str(p.return_pct),
                "start_value_eur": str(p.start_value_eur),
                "end_value_eur": str(p.end_value_eur),
                "explanation": p.explanation,
            }
            for p in points
        ]

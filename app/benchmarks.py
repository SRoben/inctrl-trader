from dataclasses import dataclass
from decimal import Decimal

from app.backtesting import CandleBar, buy_and_hold_return
from app.config import Settings


@dataclass(frozen=True)
class BenchmarkComparison:
    benchmark_name: str
    market: str | None
    total_return: Decimal


def compute_benchmarks(
    bars: list[CandleBar],
    settings: Settings,
    *,
    market: str,
) -> list[BenchmarkComparison]:
    results: list[BenchmarkComparison] = []

    if market == "BTC-EUR":
        results.append(
            BenchmarkComparison(
                benchmark_name="btc_buy_and_hold",
                market="BTC-EUR",
                total_return=buy_and_hold_return(bars),
            )
        )
    elif market == "ETH-EUR":
        results.append(
            BenchmarkComparison(
                benchmark_name="eth_buy_and_hold",
                market="ETH-EUR",
                total_return=buy_and_hold_return(bars),
            )
        )
    else:
        results.append(
            BenchmarkComparison(
                benchmark_name="asset_buy_and_hold",
                market=market,
                total_return=buy_and_hold_return(bars),
            )
        )

    whitelist = settings.asset_whitelist_list
    if whitelist:
        equal_weight = sum(
            (buy_and_hold_return(bars) for _ in whitelist),
            Decimal("0"),
        ) / Decimal(len(whitelist))
        results.append(
            BenchmarkComparison(
                benchmark_name="equal_weight_whitelist_basket",
                market=None,
                total_return=equal_weight if market == whitelist[0] else buy_and_hold_return(bars),
            )
        )

    return results

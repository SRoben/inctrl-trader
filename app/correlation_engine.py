import math
from dataclasses import dataclass
from decimal import Decimal

from app.config import Settings
from app.models import HistoricalCandle


@dataclass(frozen=True)
class CorrelationPair:
    market_a: str
    market_b: str
    correlation: Decimal


@dataclass(frozen=True)
class CorrelationAnalysis:
    status: str
    pairs: tuple[CorrelationPair, ...]
    high_correlation_clusters: tuple[tuple[str, ...], ...]
    cluster_avg_correlation: Decimal
    allocation_multiplier: Decimal
    highly_correlated: bool
    explanation: str


class CorrelationEngine:
    """Estimate rolling correlations; prevent clustered assets acting independent."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def analyze(self, candle_map: dict[str, list[HistoricalCandle]]) -> CorrelationAnalysis:
        markets = [
            market
            for market in self._settings.correlation_cluster_markets_list
            if market in candle_map and len(candle_map[market]) >= 5
        ]
        pairs: list[CorrelationPair] = []
        correlations: list[float] = []
        high_thr = float(self._settings.correlation_high_threshold)

        for index, market_a in enumerate(markets):
            for market_b in markets[index + 1 :]:
                corr = self._pearson(
                    self._returns(candle_map[market_a]),
                    self._returns(candle_map[market_b]),
                )
                corr_dec = Decimal(str(round(corr, 4)))
                pairs.append(
                    CorrelationPair(market_a=market_a, market_b=market_b, correlation=corr_dec)
                )
                correlations.append(abs(corr))

        if not correlations:
            penalty = Decimal(str(self._settings.correlation_insufficient_penalty))
            return CorrelationAnalysis(
                status="insufficient_data",
                pairs=tuple(pairs),
                high_correlation_clusters=(),
                cluster_avg_correlation=Decimal("0"),
                allocation_multiplier=penalty,
                highly_correlated=False,
                explanation=(
                    "Insufficient correlation data; applying conservative "
                    f"allocation penalty {penalty:.2f}."
                ),
            )

        avg = Decimal(str(sum(correlations) / len(correlations)))
        highly_correlated = avg >= Decimal(str(high_thr))
        penalty = Decimal(str(self._settings.correlation_allocation_penalty))
        multiplier = Decimal("1")
        if highly_correlated:
            multiplier = max(Decimal("0.25"), Decimal("1") - (avg * penalty))

        clusters = self._find_clusters(markets, pairs, high_thr)
        status = "high_correlation" if highly_correlated else "ok"
        explanation = (
            f"Correlation {status}: avg |r|={avg:.2f}, "
            f"{len(clusters)} cluster(s), multiplier {multiplier:.2f}."
        )
        return CorrelationAnalysis(
            status=status,
            pairs=tuple(pairs),
            high_correlation_clusters=tuple(clusters),
            cluster_avg_correlation=avg,
            allocation_multiplier=multiplier,
            highly_correlated=highly_correlated,
            explanation=explanation,
        )

    def market_allocation_multiplier(
        self,
        market: str,
        analysis: CorrelationAnalysis,
        held_markets: set[str],
    ) -> Decimal:
        if analysis.status == "insufficient_data":
            return analysis.allocation_multiplier
        if market not in self._settings.correlation_cluster_markets_list:
            return Decimal("1")
        cluster_held = held_markets.intersection(self._settings.correlation_cluster_markets_list)
        if not cluster_held or market in cluster_held:
            return analysis.allocation_multiplier if analysis.highly_correlated else Decimal("1")
        return analysis.allocation_multiplier

    def _find_clusters(
        self,
        markets: list[str],
        pairs: list[CorrelationPair],
        threshold: float,
    ) -> list[tuple[str, ...]]:
        adjacency: dict[str, set[str]] = {market: set() for market in markets}
        for pair in pairs:
            if abs(float(pair.correlation)) >= threshold:
                adjacency[pair.market_a].add(pair.market_b)
                adjacency[pair.market_b].add(pair.market_a)

        visited: set[str] = set()
        clusters: list[tuple[str, ...]] = []
        for market in markets:
            if market in visited:
                continue
            stack = [market]
            component: list[str] = []
            while stack:
                node = stack.pop()
                if node in visited:
                    continue
                visited.add(node)
                component.append(node)
                stack.extend(adjacency[node] - visited)
            if len(component) >= 2:
                clusters.append(tuple(sorted(component)))
        return clusters

    @staticmethod
    def _returns(candles: list[HistoricalCandle]) -> list[float]:
        lookback = min(len(candles), 30)
        window = candles[-lookback:]
        returns: list[float] = []
        for index in range(1, len(window)):
            prev = float(window[index - 1].close)
            curr = float(window[index].close)
            if prev > 0 and curr > 0:
                returns.append(math.log(curr / prev))
        return returns

    @staticmethod
    def _pearson(series_a: list[float], series_b: list[float]) -> float:
        length = min(len(series_a), len(series_b))
        if length < 3:
            return 0.0
        a = series_a[-length:]
        b = series_b[-length:]
        mean_a = sum(a) / length
        mean_b = sum(b) / length
        num = sum((a[i] - mean_a) * (b[i] - mean_b) for i in range(length))
        den_a = math.sqrt(sum((value - mean_a) ** 2 for value in a))
        den_b = math.sqrt(sum((value - mean_b) ** 2 for value in b))
        if den_a == 0 or den_b == 0:
            return 0.0
        return num / (den_a * den_b)

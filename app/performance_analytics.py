"""Paper portfolio performance analytics."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.market_data import get_latest_snapshots
from app.models import (
    CircuitBreakerEvent,
    ExecutionResult,
    PaperPortfolioSnapshot,
    PaperTrade,
    SignalOutcomeEvaluation,
    TradingDecision,
)
from app.portfolio import get_portfolio_state


@dataclass(frozen=True)
class PerformanceSummary:
    total_return_pct: Decimal
    monthly_return_pct: Decimal
    daily_return_pct: Decimal
    win_rate: Decimal
    loss_rate: Decimal
    expectancy_eur: Decimal
    profit_factor: Decimal
    average_win_eur: Decimal
    average_loss_eur: Decimal
    max_drawdown_pct: Decimal
    benchmark_return_pct: Decimal
    excess_return_vs_btc_pct: Decimal
    excess_return_vs_eth_pct: Decimal
    excess_return_vs_basket_pct: Decimal
    number_of_trades: int
    number_of_signals: int
    idle_count: int
    avoided_risk_count: int
    risk_incident_count: int
    explanation: str

    def to_dict(self) -> dict:
        return {
            "total_return_pct": str(self.total_return_pct),
            "monthly_return_pct": str(self.monthly_return_pct),
            "daily_return_pct": str(self.daily_return_pct),
            "win_rate": str(self.win_rate),
            "loss_rate": str(self.loss_rate),
            "expectancy_eur": str(self.expectancy_eur),
            "profit_factor": str(self.profit_factor),
            "average_win_eur": str(self.average_win_eur),
            "average_loss_eur": str(self.average_loss_eur),
            "max_drawdown_pct": str(self.max_drawdown_pct),
            "benchmark_return_pct": str(self.benchmark_return_pct),
            "excess_return_vs_btc_pct": str(self.excess_return_vs_btc_pct),
            "excess_return_vs_eth_pct": str(self.excess_return_vs_eth_pct),
            "excess_return_vs_basket_pct": str(self.excess_return_vs_basket_pct),
            "number_of_trades": self.number_of_trades,
            "number_of_signals": self.number_of_signals,
            "idle_count": self.idle_count,
            "avoided_risk_count": self.avoided_risk_count,
            "risk_incident_count": self.risk_incident_count,
            "explanation": self.explanation,
        }


class PerformanceAnalyticsService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def build_summary(
        self,
        *,
        benchmark_returns: dict[str, Decimal] | None = None,
    ) -> PerformanceSummary:
        benchmark_returns = benchmark_returns or {}
        initial = Decimal(str(self._settings.paper_initial_eur))
        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

        trade_count = int(
            await self._session.scalar(select(func.count(PaperTrade.id))) or 0
        )
        signal_count = int(
            await self._session.scalar(select(func.count(TradingDecision.id))) or 0
        )
        idle_count = int(
            await self._session.scalar(
                select(func.count(ExecutionResult.id)).where(
                    ExecutionResult.status == "idle"
                )
            )
            or 0
        )

        outcomes = list(
            (await self._session.execute(select(SignalOutcomeEvaluation))).scalars()
        )
        avoided = sum(1 for o in outcomes if o.outcome == "avoided_loss")
        wins = [o for o in outcomes if o.outcome == "win"]
        losses = [o for o in outcomes if o.outcome == "loss"]
        win_rate = Decimal(len(wins)) / Decimal(max(len(wins) + len(losses), 1))
        loss_rate = Decimal("1") - win_rate

        portfolio_return = (
            (portfolio.total_value_eur - initial) / initial
            if initial > 0
            else Decimal("0")
        )
        max_dd = await self._max_drawdown_from_snapshots()
        daily, monthly = await self._period_returns()

        avg_win, avg_loss, profit_factor, expectancy = self._trade_stats()

        btc_ret = benchmark_returns.get("btc_buy_and_hold", Decimal("0"))
        eth_ret = benchmark_returns.get("eth_buy_and_hold", Decimal("0"))
        basket_ret = benchmark_returns.get("equal_weight_whitelist_basket", Decimal("0"))

        risk_incidents = int(
            await self._session.scalar(
                select(func.count(CircuitBreakerEvent.id)).where(
                    CircuitBreakerEvent.triggered.is_(True)
                )
            )
            or 0
        )

        return PerformanceSummary(
            total_return_pct=portfolio_return,
            monthly_return_pct=monthly,
            daily_return_pct=daily,
            win_rate=win_rate,
            loss_rate=loss_rate,
            expectancy_eur=expectancy,
            profit_factor=profit_factor,
            average_win_eur=avg_win,
            average_loss_eur=avg_loss,
            max_drawdown_pct=max_dd,
            benchmark_return_pct=basket_ret,
            excess_return_vs_btc_pct=portfolio_return - btc_ret,
            excess_return_vs_eth_pct=portfolio_return - eth_ret,
            excess_return_vs_basket_pct=portfolio_return - basket_ret,
            number_of_trades=trade_count,
            number_of_signals=signal_count,
            idle_count=idle_count,
            avoided_risk_count=avoided,
            risk_incident_count=risk_incidents,
            explanation=(
                f"Paper portfolio €{portfolio.total_value_eur:.2f} "
                f"({portfolio_return:.2%} vs €{initial:.2f} initial). "
                f"{trade_count} trades, {signal_count} signals, {idle_count} idle."
            ),
        )

    async def monthly_returns(self) -> list[dict]:
        rows = await self._session.execute(
            select(PaperPortfolioSnapshot).order_by(PaperPortfolioSnapshot.created_utc.asc())
        )
        snapshots = list(rows.scalars())
        if len(snapshots) < 2:
            return []

        monthly: list[dict] = []
        by_month: dict[str, list[PaperPortfolioSnapshot]] = {}
        for snap in snapshots:
            key = snap.created_utc.strftime("%Y-%m")
            by_month.setdefault(key, []).append(snap)

        prev_value: Decimal | None = None
        for month in sorted(by_month.keys()):
            last_snap = by_month[month][-1]
            value = last_snap.total_value_eur
            if prev_value is None:
                ret = Decimal("0")
            elif prev_value > 0:
                ret = (value - prev_value) / prev_value
            else:
                ret = Decimal("0")
            monthly.append(
                {
                    "month": month,
                    "end_value_eur": str(value),
                    "return_pct": str(ret),
                }
            )
            prev_value = value
        return monthly

    async def _max_drawdown_from_snapshots(self) -> Decimal:
        rows = await self._session.execute(
            select(PaperPortfolioSnapshot.total_value_eur).order_by(
                PaperPortfolioSnapshot.created_utc.asc()
            )
        )
        values = [row[0] for row in rows.all()]
        if not values:
            return Decimal("0")
        peak = values[0]
        max_dd = Decimal("0")
        for value in values:
            if value > peak:
                peak = value
            if peak > 0:
                dd = (peak - value) / peak
                if dd > max_dd:
                    max_dd = dd
        return max_dd

    async def _period_returns(self) -> tuple[Decimal, Decimal]:
        rows = await self._session.execute(
            select(PaperPortfolioSnapshot)
            .order_by(PaperPortfolioSnapshot.created_utc.desc())
            .limit(2)
        )
        snaps = list(rows.scalars())
        if len(snaps) < 2:
            return Decimal("0"), Decimal("0")
        latest, prior = snaps[0], snaps[1]
        if prior.total_value_eur <= 0:
            return Decimal("0"), Decimal("0")
        daily = (latest.total_value_eur - prior.total_value_eur) / prior.total_value_eur
        return daily, daily * Decimal("30")

    def _trade_stats(self) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        return Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0")

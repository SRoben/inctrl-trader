"""Capital tier recommendations — never auto-promotes or enables live trading."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.capital_promotion import PROMOTION_TIERS, CapitalPromotionFramework
from app.config import Settings
from app.live_readiness_gate import LiveReadinessGate
from app.market_data import get_latest_snapshots
from app.portfolio import get_portfolio_state


@dataclass(frozen=True)
class CapitalPromotionReport:
    recommended_capital_limit: str
    current_status: str
    tier_eur: int
    passed_checks: tuple[str, ...]
    failed_checks: tuple[str, ...]
    warnings: tuple[str, ...]
    auto_increase: bool
    live_readiness_status: str
    explanation: str

    def to_dict(self) -> dict:
        return {
            "recommended_capital_limit": self.recommended_capital_limit,
            "current_status": self.current_status,
            "tier_eur": self.tier_eur,
            "passed_checks": list(self.passed_checks),
            "failed_checks": list(self.failed_checks),
            "warnings": list(self.warnings),
            "auto_increase": self.auto_increase,
            "live_readiness_status": self.live_readiness_status,
            "explanation": self.explanation,
        }


class CapitalPromotionService:
    """Recommend live capital tiers based on readiness and framework checks."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._framework = CapitalPromotionFramework(session, settings)
        self._readiness = LiveReadinessGate(session, settings)

    async def evaluate(
        self,
        *,
        regime=None,
        drawdown=None,
        persist_readiness: bool = False,
    ) -> CapitalPromotionReport:
        from app.drawdown_protection import DrawdownProtectionService
        from app.historical_data import fetch_stored_candles
        from app.market_regime import MarketRegimeDetector

        snapshots = await get_latest_snapshots(self._session)
        mark_prices = {m: s.last for m, s in snapshots.items()}
        portfolio = await get_portfolio_state(
            self._session, self._settings, mark_prices=mark_prices
        )

        if drawdown is None:
            drawdown = await DrawdownProtectionService(self._session, self._settings).evaluate(
                mark_prices=mark_prices
            )
        if regime is None:
            btc_candles = await fetch_stored_candles(
                self._session,
                market=self._settings.alpha_benchmark_market,
                timeframe=self._settings.alpha_timeframe,
            )
            regime = MarketRegimeDetector(self._settings).detect(btc_candles)

        framework_status = await self._framework.evaluate(
            portfolio_value=portfolio.total_value_eur,
            regime=regime,
            drawdown=drawdown,
        )
        readiness = await self._readiness.evaluate(persist=persist_readiness)

        recommended = self._merge_recommendation(
            framework_status.recommended_capital_limit,
            readiness.recommended_capital_limit,
            readiness.status,
        )
        tier_eur = self._tier_to_eur(recommended)
        warnings = list(framework_status.warnings) + list(readiness.warnings)
        if readiness.status == "not_ready":
            warnings = list(warnings) + ["live_readiness_not_ready"]

        return CapitalPromotionReport(
            recommended_capital_limit=recommended,
            current_status=framework_status.current_status,
            tier_eur=tier_eur,
            passed_checks=framework_status.passed_checks + readiness.passed_checks,
            failed_checks=framework_status.failed_checks + readiness.failed_checks,
            warnings=tuple(dict.fromkeys(warnings)),
            auto_increase=False,
            live_readiness_status=readiness.status,
            explanation=(
                f"{framework_status.explanation} | Readiness: {readiness.explanation}"
            ),
        )

    @staticmethod
    def _merge_recommendation(framework: str, readiness: str, readiness_status: str) -> str:
        if readiness_status in {
            "not_ready",
            "paper_validation_required",
            "review_required",
        }:
            return "paper_only"
        if framework == "paper_only":
            return readiness
        tier_order = {t: i for i, t in enumerate(PROMOTION_TIERS)}
        fw_rank = tier_order.get(framework, 0)
        rd_rank = tier_order.get(readiness, 0)
        return framework if fw_rank <= rd_rank else readiness

    @staticmethod
    def _tier_to_eur(status: str) -> int:
        mapping = {
            "paper_only": 0,
            "300_eur_live_candidate": 300,
            "1000_eur_live_candidate": 1000,
            "5000_eur_live_candidate": 5000,
            "15000_eur_live_candidate": 15000,
            "50000_eur_live_candidate": 50000,
            "0_eur_live": 0,
        }
        return mapping.get(status, 0)

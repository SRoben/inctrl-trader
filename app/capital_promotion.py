from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.drawdown_protection import DrawdownStatus
from app.market_regime import RegimeDetection
from app.models import AuditLog, BacktestResult, PaperTrade, TradingDecision, WalkForwardResult

PROMOTION_TIERS = (
    "paper_only",
    "300_eur_live_candidate",
    "1000_eur_live_candidate",
    "5000_eur_live_candidate",
    "15000_eur_live_candidate",
    "50000_eur_live_candidate",
)


@dataclass(frozen=True)
class CapitalPromotionRecommendation:
    current_capital_eur: Decimal
    current_tier_eur: int
    recommended_tier_eur: int | None
    eligible: bool
    auto_increase: bool
    explanation: str


@dataclass(frozen=True)
class CapitalPromotionStatus:
    recommended_capital_limit: str
    current_status: str
    passed_checks: tuple[str, ...]
    failed_checks: tuple[str, ...]
    warnings: tuple[str, ...]
    auto_increase: bool
    explanation: str


class CapitalPromotionFramework:
    """Recommend live capital tiers — never auto-increase. Does not enable live trading."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def evaluate(
        self,
        *,
        portfolio_value: Decimal,
        regime: RegimeDetection,
        drawdown: DrawdownStatus,
    ) -> CapitalPromotionStatus:
        passed: list[str] = []
        failed: list[str] = []
        warnings: list[str] = []

        decision_count = await self._session.scalar(select(func.count(TradingDecision.id))) or 0
        trade_count = await self._session.scalar(select(func.count(PaperTrade.id))) or 0
        audit_count = await self._session.scalar(select(func.count(AuditLog.id))) or 0
        backtest_count = await self._session.scalar(select(func.count(BacktestResult.id))) or 0
        wf_promoted = await self._session.scalar(
            select(func.count(WalkForwardResult.id)).where(WalkForwardResult.promoted.is_(True))
        ) or 0

        if decision_count >= self._settings.capital_promotion_min_decisions:
            passed.append("min_decisions")
        else:
            failed.append("min_decisions")

        if trade_count >= self._settings.capital_promotion_min_trades:
            passed.append("min_trades")
        else:
            failed.append("min_trades")

        if audit_count > 0:
            passed.append("audit_trail_present")
        else:
            failed.append("audit_trail_present")

        if backtest_count > 0:
            passed.append("backtest_evidence")
        else:
            failed.append("backtest_evidence")

        if wf_promoted > 0:
            passed.append("walk_forward_promoted")
        else:
            failed.append("walk_forward_promoted")

        paper_validation_complete = (
            decision_count >= self._settings.capital_promotion_min_decisions
            and trade_count >= self._settings.capital_promotion_min_trades
            and backtest_count > 0
            and wf_promoted > 0
            and audit_count > 0
        )
        if paper_validation_complete:
            passed.append("paper_validation_complete")
        else:
            failed.append("paper_validation_complete")

        if not drawdown.protection_active:
            passed.append("drawdown_acceptable")
        else:
            failed.append("drawdown_acceptable")

        if regime.regime not in {"bear"} and "panic" not in regime.tags:
            passed.append("regime_acceptable")
        else:
            failed.append("regime_acceptable")

        if len(failed) > 2 or not paper_validation_complete:
            current = "paper_only"
            recommended = "paper_only"
        elif portfolio_value < Decimal("300"):
            current = "paper_only"
            recommended = "paper_only"
        elif portfolio_value < Decimal("1000"):
            current = "300_eur_live_candidate"
            recommended = "1000_eur_live_candidate" if len(failed) <= 1 else current
        elif portfolio_value < Decimal("5000"):
            current = "1000_eur_live_candidate"
            recommended = "5000_eur_live_candidate" if not failed else current
        elif portfolio_value < Decimal("15000"):
            current = "5000_eur_live_candidate"
            recommended = "15000_eur_live_candidate" if not failed else current
        elif portfolio_value < Decimal("50000"):
            current = "15000_eur_live_candidate"
            recommended = "50000_eur_live_candidate" if not failed else current
        else:
            current = "50000_eur_live_candidate"
            recommended = current

        if self._settings.live_trading_enabled:
            warnings.append("live_trading_enabled_in_config_but_not_used")

        explanation = (
            f"Capital promotion status '{current}'; recommended limit '{recommended}'. "
            f"Passed {len(passed)}/{len(passed) + len(failed)} checks. "
            "Live trading is NOT enabled — recommendation only."
        )
        return CapitalPromotionStatus(
            recommended_capital_limit=recommended,
            current_status=current,
            passed_checks=tuple(passed),
            failed_checks=tuple(failed),
            warnings=tuple(warnings),
            auto_increase=False,
            explanation=explanation,
        )

    def recommend(
        self,
        current_capital_eur: Decimal,
        *,
        regime: RegimeDetection,
        drawdown: DrawdownStatus,
        months_profitable: int = 0,
    ) -> CapitalPromotionRecommendation:
        return CapitalPromotionRecommendation(
            current_capital_eur=current_capital_eur,
            current_tier_eur=0,
            recommended_tier_eur=None,
            eligible=False,
            auto_increase=False,
            explanation="Use GET /capital/promotion-status for full capital promotion evaluation.",
        )

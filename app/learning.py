from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit_service import AuditLogService
from app.backtesting import BacktestMetrics
from app.config import Settings
from app.models import AssetWeight, StrategyWeight
from app.walk_forward import WalkForwardEvaluation


class LearningService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def update_from_research(
        self,
        *,
        correlation_id: str,
        run_id: str,
        strategy: str,
        market: str,
        backtest: BacktestMetrics,
        walk_forward: WalkForwardEvaluation,
    ) -> tuple[StrategyWeight, AssetWeight]:
        evidence_score = walk_forward.combined_score
        promoted = self._is_promoted(backtest, walk_forward)

        strategy_weight = StrategyWeight(
            strategy=strategy,
            weight=self._strategy_weight(walk_forward, promoted),
            confidence_threshold=self._confidence_threshold(promoted),
            evidence_score=evidence_score,
            promoted=promoted,
            source_run_id=run_id,
            context_json={
                "train_trades": walk_forward.train_metrics.number_of_trades,
                "test_trades": walk_forward.test_metrics.number_of_trades,
                "combined_score": str(walk_forward.combined_score),
                "reason": walk_forward.reason,
            },
        )
        asset_weight = AssetWeight(
            market=market,
            weight=self._asset_weight(backtest, walk_forward, promoted),
            drawdown_penalty=backtest.max_drawdown,
            evidence_score=evidence_score,
            promoted=promoted,
            source_run_id=run_id,
            context_json={
                "excess_return": str(backtest.excess_return),
                "max_drawdown": str(backtest.max_drawdown),
            },
        )
        self._session.add(strategy_weight)
        self._session.add(asset_weight)
        await self._session.flush()

        audit = AuditLogService(self._session)
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="learning.weights.updated",
            event_source="learning",
            payload_json={
                "run_id": run_id,
                "strategy": strategy,
                "market": market,
                "promoted": promoted,
                "strategy_weight": str(strategy_weight.weight),
                "asset_weight": str(asset_weight.weight),
                "risk_rules_modified": False,
            },
        )
        return strategy_weight, asset_weight

    def _is_promoted(
        self,
        backtest: BacktestMetrics,
        walk_forward: WalkForwardEvaluation,
    ) -> bool:
        if not walk_forward.promoted:
            return False
        if backtest.number_of_trades < self._settings.evidence_min_sample_size:
            return False
        min_wf = Decimal(str(self._settings.evidence_min_walk_forward_score))
        if walk_forward.combined_score < min_wf:
            return False
        if backtest.risk_adjusted_score < Decimal(str(self._settings.evidence_min_backtest_score)):
            return False
        if backtest.profit_factor < Decimal(str(self._settings.evidence_min_profit_factor)):
            return False
        return True

    def _strategy_weight(self, walk_forward: WalkForwardEvaluation, promoted: bool) -> Decimal:
        if not promoted:
            return Decimal("0")
        return max(walk_forward.combined_score, Decimal("0"))

    def _asset_weight(
        self,
        backtest: BacktestMetrics,
        walk_forward: WalkForwardEvaluation,
        promoted: bool,
    ) -> Decimal:
        if not promoted:
            return Decimal("0")
        penalty = backtest.max_drawdown
        raw = max(walk_forward.combined_score - penalty, Decimal("0"))
        return raw

    def _confidence_threshold(self, promoted: bool) -> Decimal:
        base = Decimal(str(self._settings.evidence_min_confidence_level))
        if promoted:
            return base
        return min(base + Decimal("0.1"), Decimal("1"))

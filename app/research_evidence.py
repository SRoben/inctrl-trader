from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import BacktestResult, StrategyWeight, WalkForwardResult


@dataclass(frozen=True)
class EvidenceRecord:
    strategy: str
    asset: str
    timeframe: str
    market_regime: str
    backtest_score: Decimal
    walk_forward_score: Decimal
    benchmark_comparison: Decimal
    sample_size: int
    confidence_level: Decimal
    promoted: bool
    blocked_reason: str | None


class ResearchEvidenceService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def build_evidence_report(self) -> dict:
        records = await self._collect_records()
        promoted_strategies = [r for r in records if r.promoted]
        promoted_assets = sorted({r.asset for r in records if r.promoted})
        blocked = [
            {
                "strategy": r.strategy,
                "asset": r.asset,
                "timeframe": r.timeframe,
                "reason": r.blocked_reason,
            }
            for r in records
            if not r.promoted
        ]
        return {
            "strategies_with_evidence": [
                {
                    "strategy": r.strategy,
                    "asset": r.asset,
                    "timeframe": r.timeframe,
                    "market_regime": r.market_regime,
                    "backtest_score": str(r.backtest_score),
                    "walk_forward_score": str(r.walk_forward_score),
                    "benchmark_comparison": str(r.benchmark_comparison),
                    "sample_size": r.sample_size,
                    "confidence_level": str(r.confidence_level),
                }
                for r in promoted_strategies
            ],
            "assets_with_evidence": promoted_assets,
            "blocked_strategies": blocked,
            "thresholds": {
                "min_backtest_score": self._settings.evidence_min_backtest_score,
                "min_walk_forward_score": self._settings.evidence_min_walk_forward_score,
                "min_sample_size": self._settings.evidence_min_sample_size,
                "min_confidence_level": self._settings.evidence_min_confidence_level,
                "min_profit_factor": self._settings.evidence_min_profit_factor,
            },
        }

    async def _collect_records(self) -> list[EvidenceRecord]:
        wf_rows = await self._session.execute(
            select(WalkForwardResult).order_by(WalkForwardResult.created_utc.desc()).limit(50)
        )
        records: list[EvidenceRecord] = []
        for wf in wf_rows.scalars():
            backtest = await self._session.scalar(
                select(BacktestResult).where(BacktestResult.run_id == wf.run_id)
            )
            strategy_weight = await self._session.scalar(
                select(StrategyWeight)
                .where(StrategyWeight.source_run_id == wf.run_id)
                .order_by(StrategyWeight.created_utc.desc())
            )
            if backtest is None:
                continue
            promoted = bool(strategy_weight.promoted) if strategy_weight else wf.promoted
            blocked = None if promoted else wf.reason
            records.append(
                EvidenceRecord(
                    strategy=wf.strategy,
                    asset=wf.market,
                    timeframe=wf.timeframe,
                    market_regime="unknown",
                    backtest_score=backtest.risk_adjusted_score,
                    walk_forward_score=wf.combined_score,
                    benchmark_comparison=backtest.excess_return,
                    sample_size=backtest.number_of_trades,
                    confidence_level=strategy_weight.confidence_threshold
                    if strategy_weight
                    else Decimal(str(self._settings.evidence_min_confidence_level)),
                    promoted=promoted,
                    blocked_reason=blocked,
                )
            )
        return records

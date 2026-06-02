"""Orchestrates harvest → data quality → ranking → paper run → signal evaluation."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit_service import AuditLogService
from app.config import Settings
from app.data_quality import DataQualityService
from app.exchanges.bitvavo import BitvavoClient
from app.exchanges.errors import BitvavoApiError
from app.historical_data import fetch_stored_candles
from app.market_data import (
    MarketHarvestError,
    get_latest_snapshots,
    harvest_market_snapshots,
)
from app.opportunity_ranking import OpportunityRankingEngine
from app.paper_pipeline import run_paper_once
from app.signal_outcome_evaluator import SignalOutcomeEvaluator


@dataclass(frozen=True)
class WorkerRunOnceResult:
    decision_id: str | None
    correlation_id: str
    status: str
    reason: str
    harvest_status: str
    harvested_markets: tuple[str, ...]
    data_quality_global_ok: bool
    data_quality_reason: str | None
    opportunity_count: int
    paper_status: str | None
    paper_reason: str | None
    market: str | None = None
    execution_status: str | None = None
    signals_evaluated: int = 0

    def to_dict(self) -> dict:
        return {
            "decision_id": self.decision_id,
            "correlation_id": self.correlation_id,
            "status": self.status,
            "reason": self.reason,
            "harvest_status": self.harvest_status,
            "harvested_markets": list(self.harvested_markets),
            "data_quality_global_ok": self.data_quality_global_ok,
            "data_quality_reason": self.data_quality_reason,
            "opportunity_count": self.opportunity_count,
            "paper_status": self.paper_status,
            "paper_reason": self.paper_reason,
            "market": self.market,
            "execution_status": self.execution_status,
            "signals_evaluated": self.signals_evaluated,
        }


class PaperTradingWorker:
    """Full paper worker cycle; harvest must succeed before paper uses snapshots."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._data_quality = DataQualityService(settings)

    async def run_once(
        self,
        *,
        correlation_id: str,
        client: BitvavoClient,
    ) -> WorkerRunOnceResult:
        audit = AuditLogService(self._session)
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="worker.run_once.started",
            event_source="paper_trading_worker",
            payload_json={},
        )

        try:
            harvest = await harvest_market_snapshots(self._session, self._settings, client)
        except MarketHarvestError as exc:
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="worker.harvest.failed",
                event_source="paper_trading_worker",
                payload_json={
                    "reason": exc.reason,
                    "skipped": [{"market": s.market, "reason": s.reason} for s in exc.skipped],
                },
            )
            return WorkerRunOnceResult(
                decision_id=None,
                correlation_id=correlation_id,
                status="idle",
                reason="market_harvest_failed",
                harvest_status="failed",
                harvested_markets=(),
                data_quality_global_ok=False,
                data_quality_reason=None,
                opportunity_count=0,
                paper_status=None,
                paper_reason=None,
            )
        except BitvavoApiError as exc:
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="worker.harvest.failed",
                event_source="paper_trading_worker",
                payload_json={"reason": "exchange_unavailable", "detail": str(exc)},
            )
            return WorkerRunOnceResult(
                decision_id=None,
                correlation_id=correlation_id,
                status="idle",
                reason="market_harvest_failed",
                harvest_status="failed",
                harvested_markets=(),
                data_quality_global_ok=False,
                data_quality_reason=None,
                opportunity_count=0,
                paper_status=None,
                paper_reason=None,
            )

        harvested_markets = tuple(
            m for m in harvest.markets if m not in {s.market for s in harvest.skipped}
        )
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="worker.harvest.completed",
            event_source="paper_trading_worker",
            payload_json={
                "stored": harvest.stored,
                "markets": list(harvested_markets),
                "skipped": [{"market": s.market, "reason": s.reason} for s in harvest.skipped],
            },
        )

        snapshots = await get_latest_snapshots(self._session)
        candle_map = await self._load_latest_candle_map()
        dq = self._data_quality.analyze(snapshots, candle_map=candle_map)
        dq_reason = dq.global_block_reason

        ranking = OpportunityRankingEngine(self._session, self._settings)
        rank_result = await ranking.rank_opportunities(persist=False)
        opportunity_count = int(
            rank_result.get("generation_metrics", {}).get(
                "actionable",
                len(rank_result.get("ranked", [])),
            )
        )

        paper = await run_paper_once(
            self._session,
            self._settings,
            correlation_id=correlation_id,
            client=client,
        )
        evaluated = await SignalOutcomeEvaluator(self._session, self._settings).evaluate_all(
            persist=True
        )

        await audit.record_event(
            correlation_id=correlation_id,
            event_type="worker.run_once.completed",
            event_source="paper_trading_worker",
            payload_json={
                "harvest_stored": harvest.stored,
                "data_quality_global_ok": dq.global_ok,
                "data_quality_reason": dq_reason,
                "opportunity_count": opportunity_count,
                "paper_status": paper.status,
                "paper_reason": paper.reason,
            },
        )

        top_reason = self._resolve_top_reason(
            harvest_ok=True,
            dq_global_ok=dq.global_ok,
            dq_reason=dq_reason,
            paper_reason=paper.reason,
        )

        return WorkerRunOnceResult(
            decision_id=paper.decision_id,
            correlation_id=correlation_id,
            status=paper.status,
            reason=top_reason,
            harvest_status="ok",
            harvested_markets=harvested_markets,
            data_quality_global_ok=dq.global_ok,
            data_quality_reason=dq_reason,
            opportunity_count=opportunity_count,
            paper_status=paper.status,
            paper_reason=paper.reason,
            market=paper.market,
            execution_status=paper.execution_status,
            signals_evaluated=len(evaluated),
        )

    async def _load_latest_candle_map(self) -> dict:
        candle_map: dict = {}
        for market in self._settings.correlation_cluster_markets_list:
            candles = await fetch_stored_candles(
                self._session,
                market=market,
                timeframe=self._settings.alpha_timeframe,
            )
            if candles:
                candle_map[market] = candles[-1]
        return candle_map

    @staticmethod
    def _resolve_top_reason(
        *,
        harvest_ok: bool,
        dq_global_ok: bool,
        dq_reason: str | None,
        paper_reason: str,
    ) -> str:
        if not harvest_ok:
            return "market_harvest_failed"
        if not dq_global_ok and dq_reason:
            return dq_reason
        return paper_reason

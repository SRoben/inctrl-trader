from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.asset_universe import build_asset_universe
from app.audit_service import AuditLogService
from app.circuit_breakers import check_circuit_breakers, initialize_kill_switch
from app.clock_sync import check_clock_drift
from app.config import Settings
from app.decision_analytics import DecisionAnalyticsService
from app.decisions import (
    STRATEGY_NAME,
    create_trading_decision,
    new_decision_id,
)
from app.exchange_health import check_exchange_health
from app.exchanges.bitvavo import BitvavoClient
from app.execution_results import record_execution_result
from app.growth_signal_selector import select_growth_ranked_candidate
from app.idempotency import build_idempotency_key
from app.market_data import get_latest_snapshots
from app.order_intents import create_order_intent, mark_order_intent_status
from app.paper_run_guard import PaperRunGuard, PaperRunGuardResult
from app.paper_trading import PaperTradingEngine
from app.risk import run_risk_checks


@dataclass(frozen=True)
class RunOnceResult:
    decision_id: str
    correlation_id: str
    status: str
    reason: str
    market: str | None = None
    execution_status: str | None = None


async def run_paper_once(
    session: AsyncSession,
    settings: Settings,
    *,
    correlation_id: str,
    client: BitvavoClient,
) -> RunOnceResult:
    decision_id = new_decision_id()
    audit = AuditLogService(session)
    await initialize_kill_switch(session, settings)

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="paper.run_once.started",
        event_source="paper_pipeline",
        payload_json={"decision_id": decision_id},
    )

    universe = build_asset_universe(settings)
    snapshots = await get_latest_snapshots(session)

    guard = PaperRunGuard(session, settings)
    guard_result = await guard.evaluate(
        client,
        correlation_id=correlation_id,
        decision_id=decision_id,
    )
    if not guard_result.can_proceed:
        await _idle(
            session,
            audit,
            decision_id=decision_id,
            correlation_id=correlation_id,
            reason=guard_result.idle_reason,
            context={
                "stage": "paper_run_guard",
                "explanation": guard_result.explanation,
                **guard_result.decision_context,
            },
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=guard_result.idle_reason,
            guard_result=guard_result,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=guard_result.idle_reason,
        )

    tradable = set(guard_result.tradable_markets)
    filtered_snapshots = {m: s for m, s in snapshots.items() if m in tradable}

    exchange_health = await check_exchange_health(session, settings, client)
    if not exchange_health.healthy:
        await _idle(
            session,
            audit,
            decision_id=decision_id,
            correlation_id=correlation_id,
            reason=exchange_health.reason,
            context={"stage": "exchange_health"},
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=exchange_health.reason,
            guard_result=guard_result,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=exchange_health.reason,
        )

    clock_status = await check_clock_drift(settings, client)
    if not clock_status.ok:
        await _idle(
            session,
            audit,
            decision_id=decision_id,
            correlation_id=correlation_id,
            reason=clock_status.reason,
            context={"stage": "clock_sync", "drift_ms": clock_status.drift_ms},
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=clock_status.reason,
            guard_result=guard_result,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=clock_status.reason,
        )

    breakers = await check_circuit_breakers(session, settings)
    if not breakers.ok:
        await _idle(
            session,
            audit,
            decision_id=decision_id,
            correlation_id=correlation_id,
            reason=breakers.reason,
            context={
                "stage": "circuit_breakers",
                "breaker_type": breakers.breaker_type,
                **(breakers.context or {}),
            },
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=breakers.reason,
            guard_result=guard_result,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=breakers.reason,
        )

    selection_result = await select_growth_ranked_candidate(
        session,
        settings,
        allowed_markets=tradable,
    )
    selection = selection_result.selection
    rank_result = selection_result.rank_result
    if selection.candidate is None:
        exclusion_note = _format_dq_exclusions(guard_result)
        await _idle(
            session,
            audit,
            decision_id=decision_id,
            correlation_id=correlation_id,
            reason=selection.reason,
            context={
                "stage": "growth_signal_selection",
                "tradable_markets": list(tradable),
                "blocking_markets": list(guard_result.blocking_markets),
                "warning_markets": list(guard_result.warning_markets),
                "actionable_count": selection.actionable_count,
                "idle_allowed": selection.idle_allowed,
                "selection_explanation": selection.explanation,
                "data_quality_explanation": exclusion_note,
            },
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=selection.reason,
            guard_result=guard_result,
            rank_result=rank_result,
            selection=selection,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="idle",
            reason=selection.reason,
        )

    candidate = selection.candidate
    snapshot = filtered_snapshots[candidate.market]
    quantity = (
        Decimal(str(settings.max_position_size_eur)) / candidate.expected_price
    ).quantize(Decimal("0.00000001"))

    decision = await create_trading_decision(
        session,
        decision_id=decision_id,
        correlation_id=correlation_id,
        strategy_name=STRATEGY_NAME,
        reason=candidate.reason,
        market=candidate.market,
        side=candidate.side,
        confidence_score=candidate.confidence_score,
        context_json={
            "expected_price": str(candidate.expected_price),
            "confidence_score": str(candidate.confidence_score),
            "selection_explanation": selection.explanation,
            "expected_growth_score": (
                str(selection.top_opportunity.expected_growth_score)
                if selection.top_opportunity
                else None
            ),
            "data_quality_exclusions": list(guard_result.blocking_markets),
            "data_quality_warnings": list(guard_result.warning_markets),
        },
    )

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="trading.decision.created",
        event_source="decisions",
        payload_json={
            "decision_id": decision.decision_id,
            "market": decision.market,
            "side": decision.side,
            "reason": decision.reason,
        },
    )

    risk = await run_risk_checks(
        session,
        settings,
        universe=universe,
        snapshot=snapshot,
        side=candidate.side,
        quantity=quantity,
        expected_price=candidate.expected_price,
    )
    if not risk.approved:
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="trading.decision.rejected",
            event_source="risk",
            payload_json={"decision_id": decision_id, "reason": risk.reason},
        )
        await _record_analytics(
            session,
            settings,
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="rejected",
            reason=risk.reason,
            market=candidate.market,
            guard_result=guard_result,
            rank_result=rank_result,
            selection=selection,
        )
        return RunOnceResult(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status="rejected",
            reason=risk.reason,
            market=candidate.market,
        )

    idempotency_key = build_idempotency_key(decision_id, candidate.market, candidate.side)
    intent = await create_order_intent(
        session,
        idempotency_key=idempotency_key,
        decision_id=decision_id,
        market=candidate.market,
        side=candidate.side,
        quantity=quantity,
        expected_price=candidate.expected_price,
        max_slippage_bps=Decimal(str(settings.max_spread_bps)),
        execution_mode="paper",
        status="pending",
    )

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="order.intent.created",
        event_source="order_intents",
        payload_json={
            "decision_id": decision_id,
            "idempotency_key": idempotency_key,
            "market": intent.market,
            "side": intent.side,
        },
    )

    engine = PaperTradingEngine()
    outcome = await engine.execute(
        session,
        settings,
        intent=intent,
        correlation_id=correlation_id,
        fill_price=candidate.expected_price,
    )
    await mark_order_intent_status(session, intent, outcome.status)

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="paper.execution.completed",
        event_source="paper_trading",
        payload_json={
            "decision_id": decision_id,
            "idempotency_key": idempotency_key,
            "status": outcome.status,
            "reason": outcome.reason,
        },
    )

    final_status = "executed" if outcome.status == "filled" else "rejected"
    await _record_analytics(
        session,
        settings,
        decision_id=decision_id,
        correlation_id=correlation_id,
        status=final_status,
        reason=outcome.reason,
        market=candidate.market,
        guard_result=guard_result,
        rank_result=rank_result,
        selection=selection,
    )
    return RunOnceResult(
        decision_id=decision_id,
        correlation_id=correlation_id,
        status=final_status,
        reason=outcome.reason,
        market=candidate.market,
        execution_status=outcome.status,
    )


def _format_dq_exclusions(guard_result: PaperRunGuardResult) -> str:
    parts: list[str] = []
    if guard_result.blocking_markets:
        parts.append(
            "Excluded (blocked): "
            + ", ".join(f"{m}" for m in guard_result.blocking_markets)
        )
    if guard_result.warning_markets:
        parts.append(
            "Warnings (still tradable): "
            + ", ".join(f"{m}" for m in guard_result.warning_markets)
        )
    if guard_result.tradable_markets:
        parts.append(
            "Tradable: " + ", ".join(guard_result.tradable_markets)
        )
    return "; ".join(parts) if parts else "No tradable markets remain after data quality filtering."


async def _record_analytics(
    session: AsyncSession,
    settings: Settings,
    *,
    decision_id: str,
    correlation_id: str,
    status: str,
    reason: str,
    market: str | None = None,
    guard_result: PaperRunGuardResult | None = None,
    rank_result: dict | None = None,
    selection=None,
) -> None:
    await DecisionAnalyticsService(session, settings).record_decision(
        decision_id=decision_id,
        correlation_id=correlation_id,
        status=status,
        reason=reason,
        guard_result=guard_result,
        rank_result=rank_result,
        selection=selection,
        market=market,
    )


async def _idle(
    session: AsyncSession,
    audit: AuditLogService,
    *,
    decision_id: str,
    correlation_id: str,
    reason: str,
    context: dict,
) -> None:
    await create_trading_decision(
        session,
        decision_id=decision_id,
        correlation_id=correlation_id,
        strategy_name=STRATEGY_NAME,
        reason=reason,
        context_json=context,
    )
    await audit.record_event(
        correlation_id=correlation_id,
        event_type="trading.decision.idle",
        event_source="paper_pipeline",
        payload_json={"decision_id": decision_id, "reason": reason, **context},
    )
    await record_execution_result(
        session,
        decision_id=decision_id,
        idempotency_key=build_idempotency_key(decision_id, "idle", "none"),
        status="idle",
        reason=reason,
        simulated=True,
    )

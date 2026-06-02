from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.capital_promotion import PROMOTION_TIERS
from app.circuit_breakers import CircuitBreakerService
from app.config import Settings, get_settings
from app.correlation_engine import CorrelationEngine
from app.data_quality import DataQualityService
from app.database import get_session
from app.drawdown_protection import DrawdownProtectionService
from app.exchange_health import ExchangeHealthService
from app.historical_data import fetch_stored_candles
from app.macro_context import IMPACT_HINTS, MacroContextService
from app.market_calendar import MarketCalendarService
from app.market_data import get_latest_snapshots
from app.risk_intelligence import RiskIntelligenceService

router = APIRouter(tags=["risk-intelligence"])


class MacroManualRequest(BaseModel):
    headline: str = Field(min_length=1)
    source: str = Field(min_length=1)
    region: str = Field(min_length=1)
    impact_hint: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    expires_minutes: int | None = Field(default=None, ge=1)
    payload_json: dict[str, Any] | None = None


def _raise_validation_error(exc: ValueError) -> None:
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=str(exc),
    ) from exc


@router.get("/risk/status")
async def get_risk_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = RiskIntelligenceService(session, settings)
    report = await service.build_report(persist=False)
    return RiskIntelligenceService.report_to_dict(report)


@router.get("/risk/intelligence")
async def get_risk_intelligence(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = RiskIntelligenceService(session, settings)
    report = await service.build_report()
    return RiskIntelligenceService.report_to_dict(report)


@router.get("/regime/current")
async def get_current_regime(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = RiskIntelligenceService(session, settings)
    report = await service.build_report(persist=False)
    return RiskIntelligenceService.report_to_dict(report)["regime"]


@router.post("/macro/context/manual")
async def ingest_macro_manual(
    body: MacroManualRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    if body.impact_hint.lower() not in IMPACT_HINTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"impact_hint must be one of: {sorted(IMPACT_HINTS)}",
        )
    service = MacroContextService(session, settings)
    try:
        row = await service.ingest_manual(
            headline=body.headline,
            source=body.source,
            region=body.region,
            impact_hint=body.impact_hint,
            confidence=Decimal(str(body.confidence)),
            expires_minutes=body.expires_minutes,
            payload_json=body.payload_json,
        )
    except ValueError as exc:
        _raise_validation_error(exc)
    return {"status": "ok", "id": str(row.id), "headline": row.headline}


@router.get("/macro/context/latest")
async def get_macro_context_latest(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = MacroContextService(session, settings)
    context = await service.build_context()
    return {
        "composite_sentiment": str(context.composite_sentiment),
        "composite_risk_impact": str(context.composite_risk_impact),
        "risk_off": context.risk_off,
        "event_count": context.event_count,
        "active_events": list(context.active_events),
        "opportunity_multiplier": str(context.opportunity_multiplier),
        "explanation": context.explanation,
        "supported_impact_hints": sorted(IMPACT_HINTS),
    }


@router.post("/macro/ingest")
async def ingest_macro_legacy(
    body: dict,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Legacy macro ingest — prefer POST /macro/context/manual."""
    service = MacroContextService(session, settings)
    row = await service.ingest(
        category=body["category"],
        title=body["title"],
        sentiment_score=Decimal(str(body["sentiment_score"])),
        risk_impact=Decimal(str(body["risk_impact"])),
        source=body["source"],
        event_date=datetime.fromisoformat(body["event_date"].replace("Z", "+00:00")),
        payload_json=body.get("payload_json"),
    )
    return {"status": "ok", "id": str(row.id)}


@router.get("/market/calendar/status")
async def get_market_calendar_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = MarketCalendarService(session, settings)
    status_obj = service.session_status()
    return {
        "crypto_status": status_obj.crypto_status,
        "us_equities_status": status_obj.us_equities_status,
        "eu_equities_status": status_obj.eu_equities_status,
        "observed_utc": status_obj.observed_utc.isoformat(),
        "timezone": status_obj.timezone,
        "notes": status_obj.notes,
    }


@router.get("/correlation/matrix")
async def get_correlation_matrix(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    engine = CorrelationEngine(settings)
    candle_map = {}
    for market in settings.correlation_cluster_markets_list:
        candle_map[market] = await fetch_stored_candles(
            session,
            market=market,
            timeframe=settings.alpha_timeframe,
        )
    analysis = engine.analyze(candle_map)
    return {
        "status": analysis.status,
        "pairs": [
            {
                "market_a": p.market_a,
                "market_b": p.market_b,
                "correlation": str(p.correlation),
            }
            for p in analysis.pairs
        ],
        "high_correlation_clusters": [list(c) for c in analysis.high_correlation_clusters],
        "allocation_multiplier": str(analysis.allocation_multiplier),
        "explanation": analysis.explanation,
    }


@router.get("/exchange/health")
async def get_exchange_health(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = ExchangeHealthService(session, settings)
    status_obj = await service.latest_status()
    if status_obj is None:
        return {
            "exchange": "bitvavo",
            "healthy": False,
            "degraded": True,
            "explanation": "No health checks recorded yet.",
        }
    return {
        "exchange": status_obj.exchange,
        "healthy": status_obj.healthy,
        "degraded": status_obj.degraded,
        "latency_ms": status_obj.latency_ms,
        "recent_failures": status_obj.recent_failures,
        "timeout_count": status_obj.timeout_count,
        "rate_limit_count": status_obj.rate_limit_count,
        "score_multiplier": str(status_obj.score_multiplier),
        "reason": status_obj.reason,
        "explanation": status_obj.explanation,
        "observed_utc": status_obj.observed_utc.isoformat(),
    }


@router.get("/data-quality/status")
async def get_data_quality_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    snapshots = await get_latest_snapshots(session)
    service = DataQualityService(settings)
    status_obj = service.build_status(snapshots)
    blocked_diagnostics = [
        {
            "market": status.market,
            "tradable": status.tradable,
            "severity": status.severity,
            "failed_rule": status.failed_rule,
            "observed": status.observed,
            "threshold": status.threshold,
            "explanation": status.explanation,
            "reasons": list(status.reasons),
            "details": status.details,
            "thresholds": status.thresholds,
        }
        for status in status_obj.per_market_status
        if not status.tradable
    ]
    return {
        "global_ok": status_obj.global_ok,
        "ok": status_obj.global_ok,
        "per_market_status": [
            {
                "market": status.market,
                "tradable": status.tradable,
                "severity": status.severity,
                "failed_rule": status.failed_rule,
                "observed": status.observed,
                "threshold": status.threshold,
                "explanation": status.explanation,
                "reasons": list(status.reasons),
                "details": status.details,
                "thresholds": status.thresholds,
            }
            for status in status_obj.per_market_status
        ],
        "blocked_market_diagnostics": blocked_diagnostics,
        "blocking_markets": list(status_obj.blocking_markets),
        "warning_markets": list(status_obj.warning_markets),
        "tradable_markets": [
            status.market
            for status in status_obj.per_market_status
            if status.tradable
        ],
        "global_block_reason": status_obj.global_block_reason,
        "failure_ratio": status_obj.failure_ratio,
        "adaptive_thresholds": list(status_obj.adaptive_thresholds),
        "checked_markets": status_obj.checked_markets,
        "explanation": status_obj.explanation,
        "observed_utc": status_obj.observed_utc.isoformat(),
    }


@router.get("/data-quality/debug")
async def get_data_quality_debug(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    snapshots = await get_latest_snapshots(session)
    service = DataQualityService(settings)
    return service.build_debug(snapshots)


@router.get("/risk/circuit-breakers")
async def get_circuit_breakers(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = CircuitBreakerService(session, settings)
    status_obj = await service.build_status()
    return {
        "global_kill_switch": status_obj.global_kill_switch,
        "active_breakers": list(status_obj.active_breakers),
        "asset_kill_switches": list(status_obj.asset_kill_switches),
        "strategy_kill_switches": list(status_obj.strategy_kill_switches),
        "ok": status_obj.ok,
        "explanation": status_obj.explanation,
    }


@router.get("/risk/profile")
async def get_risk_profile(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = RiskIntelligenceService(session, settings)
    report = await service.build_report(persist=False)
    return RiskIntelligenceService.report_to_dict(report)["risk_profile"]


@router.get("/risk/drawdown")
async def get_risk_drawdown(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    snapshots = await get_latest_snapshots(session)
    mark_prices = {m: s.last for m, s in snapshots.items()}
    drawdown = await DrawdownProtectionService(session, settings).evaluate(
        mark_prices=mark_prices
    )
    return {
        "peak_value_eur": str(drawdown.peak_value_eur),
        "current_value_eur": str(drawdown.current_value_eur),
        "drawdown_pct": str(drawdown.drawdown_pct),
        "daily_drawdown_pct": str(drawdown.daily_drawdown_pct),
        "weekly_drawdown_pct": str(drawdown.weekly_drawdown_pct),
        "monthly_drawdown_pct": str(drawdown.monthly_drawdown_pct),
        "block_new_entries": drawdown.block_new_entries,
        "explanation": drawdown.explanation,
        "observed_utc": drawdown.observed_utc.isoformat(),
    }


@router.get("/capital/promotion-status")
async def get_capital_promotion_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    from app.capital_promotion_service import CapitalPromotionService

    report = await CapitalPromotionService(session, settings).evaluate()
    result = report.to_dict()
    result["supported_tiers"] = list(PROMOTION_TIERS)
    return result


@router.get("/capital/promotion")
async def get_capital_promotion_legacy(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    from app.capital_promotion_service import CapitalPromotionService

    report = await CapitalPromotionService(session, settings).evaluate()
    return report.to_dict()

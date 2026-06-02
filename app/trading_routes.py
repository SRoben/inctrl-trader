from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.asset_universe import build_asset_universe
from app.audit_service import AuditLogService
from app.circuit_breakers import is_kill_switch_active, set_kill_switch
from app.clock_sync import check_clock_drift
from app.config import Settings, get_settings
from app.correlation import get_correlation_id
from app.database import get_session
from app.exchange_health import check_exchange_health
from app.exchanges.bitvavo import BitvavoClient
from app.exchanges.errors import BitvavoApiError
from app.market_data import (
    MarketHarvestError,
    get_latest_snapshots,
    harvest_market_snapshots,
)
from app.models import MarketSnapshot, PaperTrade
from app.overtrading_guard import check_overtrading
from app.paper_pipeline import run_paper_once
from app.portfolio import get_portfolio_state
from app.secrets_safety import sanitize_balances
from app.tax_reporting import export_monthly_tax_csv

router = APIRouter(tags=["trading"])


class KillSwitchRequest(BaseModel):
    reason: str = Field(min_length=1)


class RunOnceResponse(BaseModel):
    decision_id: str
    correlation_id: str
    status: str
    reason: str
    market: str | None = None
    execution_status: str | None = None


def _require_paper_enabled(settings: Settings) -> None:
    if not settings.paper_trading_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Paper trading disabled")


@router.get("/exchange/bitvavo/time")
async def get_bitvavo_time(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    async with BitvavoClient(settings) as client:
        exchange_time = await client.get_time()
    return {
        "exchange": exchange_time.exchange,
        "server_time_ms": exchange_time.server_time_ms,
    }


@router.get("/exchange/bitvavo/account")
async def get_bitvavo_account(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    if not settings.bitvavo_api_key or not settings.bitvavo_api_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bitvavo credentials not configured",
        )
    async with BitvavoClient(settings) as client:
        balances = await client.get_balances()
    return {"exchange": "bitvavo", "balances": sanitize_balances(balances)}


@router.get("/assets/universe")
async def get_asset_universe(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    universe = build_asset_universe(settings)
    return {
        "markets": list(universe.markets),
        "excluded_stablecoins": list(universe.excluded_stablecoins),
    }


@router.post("/market/harvest/run", response_model=None)
async def run_market_harvest(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    correlation_id = get_correlation_id() or "unknown"
    audit = AuditLogService(session)

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="market.harvest.started",
        event_source="market_data",
        payload_json={"markets": list(build_asset_universe(settings).markets)},
    )

    try:
        async with BitvavoClient(settings) as client:
            result = await harvest_market_snapshots(session, settings, client)
    except MarketHarvestError as exc:
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="market.harvest.failed",
            event_source="market_data",
            payload_json={
                "reason": exc.reason,
                "skipped": [{"market": item.market, "reason": item.reason} for item in exc.skipped],
            },
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "failed",
                "reason": exc.reason,
                "stored": 0,
                "skipped": [
                    {"market": item.market, "reason": item.reason} for item in exc.skipped
                ],
            },
        )
    except BitvavoApiError as exc:
        await audit.record_event(
            correlation_id=correlation_id,
            event_type="market.harvest.failed",
            event_source="market_data",
            payload_json={"reason": str(exc), "status_code": exc.status_code},
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "failed",
                "reason": "exchange_unavailable",
                "detail": str(exc),
                "stored": 0,
            },
        )

    await audit.record_event(
        correlation_id=correlation_id,
        event_type="market.harvest.completed",
        event_source="market_data",
        payload_json={
            "stored": result.stored,
            "skipped": [{"market": item.market, "reason": item.reason} for item in result.skipped],
        },
    )

    return {
        "status": "ok",
        "stored": result.stored,
        "markets": list(result.markets),
        "skipped": [{"market": item.market, "reason": item.reason} for item in result.skipped],
    }


@router.get("/market/snapshots/latest")
async def get_latest_market_snapshots(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    snapshots = await get_latest_snapshots(session)
    return {
        market: _snapshot_to_dict(snapshot)
        for market, snapshot in snapshots.items()
    }


@router.get("/exchange/health")
async def get_exchange_health(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    async with BitvavoClient(settings) as client:
        health = await check_exchange_health(session, settings, client)
    return {
        "exchange": health.exchange,
        "healthy": health.healthy,
        "latency_ms": health.latency_ms,
        "reason": health.reason,
    }


@router.get("/clock/status")
async def get_clock_status(
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    async with BitvavoClient(settings) as client:
        clock = await check_clock_drift(settings, client)
    return {
        "ok": clock.ok,
        "drift_ms": clock.drift_ms,
        "local_time_ms": clock.local_time_ms,
        "exchange_time_ms": clock.exchange_time_ms,
        "reason": clock.reason,
    }


@router.post("/paper/run-once", response_model=RunOnceResponse)
async def paper_run_once(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunOnceResponse:
    _require_paper_enabled(settings)
    correlation_id = get_correlation_id()
    if not correlation_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="correlation_id unavailable",
        )
    async with BitvavoClient(settings) as client:
        result = await run_paper_once(
            session,
            settings,
            correlation_id=correlation_id,
            client=client,
        )
    return RunOnceResponse(
        decision_id=result.decision_id,
        correlation_id=result.correlation_id,
        status=result.status,
        reason=result.reason,
        market=result.market,
        execution_status=result.execution_status,
    )


@router.get("/paper/portfolio")
async def get_paper_portfolio(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    snapshots = await get_latest_snapshots(session)
    mark_prices = {market: Decimal(str(snapshot.last)) for market, snapshot in snapshots.items()}
    state = await get_portfolio_state(session, settings, mark_prices=mark_prices)
    return {
        "cash_eur": str(state.cash_eur),
        "total_value_eur": str(state.total_value_eur),
        "positions": {
            market: {
                "quantity": str(position.quantity),
                "avg_price_eur": str(position.avg_price_eur),
            }
            for market, position in state.positions.items()
        },
    }


@router.get("/paper/trades")
async def get_paper_trades(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict[str, Any]]:
    result = await session.execute(select(PaperTrade).order_by(PaperTrade.created_utc.desc()))
    return [
        {
            "id": str(trade.id),
            "decision_id": trade.decision_id,
            "correlation_id": trade.correlation_id,
            "market": trade.market,
            "side": trade.side,
            "quantity": str(trade.quantity),
            "price": str(trade.price),
            "fee_eur": str(trade.fee_eur),
            "created_utc": trade.created_utc.isoformat(),
        }
        for trade in result.scalars()
    ]


@router.post("/paper/kill-switch")
async def activate_kill_switch(
    body: KillSwitchRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    await set_kill_switch(session, True, body.reason)
    return {"active": True, "reason": body.reason}


@router.delete("/paper/kill-switch")
async def deactivate_kill_switch(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    await set_kill_switch(session, False, "manual_reset")
    return {"active": False}


@router.get("/risk/status")
async def get_risk_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    kill_switch = await is_kill_switch_active(session)
    overtrading = await check_overtrading(session, settings)
    return {
        "trading_mode": settings.trading_mode,
        "live_trading_enabled": settings.live_trading_enabled,
        "paper_trading_enabled": settings.paper_trading_enabled,
        "kill_switch_active": kill_switch,
        "overtrading_ok": overtrading.ok,
        "overtrading_reason": overtrading.reason,
        "limits": {
            "max_position_size_eur": settings.max_position_size_eur,
            "max_open_positions": settings.max_open_positions,
            "max_trades_per_day": settings.max_trades_per_day,
            "max_trades_per_asset_per_day": settings.max_trades_per_asset_per_day,
            "max_daily_loss_eur": settings.max_daily_loss_eur,
            "max_weekly_loss_eur": settings.max_weekly_loss_eur,
            "max_spread_bps": settings.max_spread_bps,
            "paper_min_confidence_score": settings.paper_min_confidence_score,
        },
    }


@router.get("/tax/monthly-csv")
async def get_monthly_tax_csv(
    session: Annotated[AsyncSession, Depends(get_session)],
    month: Annotated[str, Query(pattern=r"^\d{4}-\d{2}$")],
) -> PlainTextResponse:
    export_run = await export_monthly_tax_csv(session, month)
    return PlainTextResponse(content=export_run.csv_content, media_type="text/csv")


def _snapshot_to_dict(snapshot: MarketSnapshot) -> dict[str, Any]:
    return {
        "market": snapshot.market,
        "bid": str(snapshot.bid),
        "ask": str(snapshot.ask),
        "last": str(snapshot.last),
        "spread_bps": str(snapshot.spread_bps),
        "volume_24h": str(snapshot.volume_24h) if snapshot.volume_24h is not None else None,
        "source": snapshot.source,
        "fetched_utc": snapshot.fetched_utc.isoformat(),
        "created_utc": snapshot.created_utc.isoformat(),
    }

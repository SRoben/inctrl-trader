from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.market_data import get_latest_snapshots
from app.models import AppMetadata, CircuitBreakerEvent, HistoricalCandle, PaperTrade
from app.portfolio import get_portfolio_state

KILL_SWITCH_KEY = "paper_kill_switch"
ASSET_KILL_PREFIX = "kill_switch_asset:"
STRATEGY_KILL_PREFIX = "kill_switch_strategy:"
DAILY_BASELINE_DATE_KEY = "paper_daily_baseline_date"
DAILY_BASELINE_VALUE_KEY = "paper_daily_baseline_eur"
WEEKLY_BASELINE_DATE_KEY = "paper_weekly_baseline_date"
WEEKLY_BASELINE_VALUE_KEY = "paper_weekly_baseline_eur"


@dataclass(frozen=True)
class CircuitBreakerResult:
    ok: bool
    reason: str
    breaker_type: str | None = None
    context: dict[str, str] | None = None


@dataclass(frozen=True)
class CircuitBreakerStatus:
    global_kill_switch: bool
    active_breakers: tuple[dict, ...]
    asset_kill_switches: tuple[str, ...]
    strategy_kill_switches: tuple[str, ...]
    ok: bool
    explanation: str


@dataclass(frozen=True)
class PeriodLossSnapshot:
    pnl_eur: Decimal
    baseline_eur: Decimal
    current_value_eur: Decimal


async def initialize_kill_switch(session: AsyncSession, settings: Settings) -> None:
    existing = await session.get(AppMetadata, KILL_SWITCH_KEY)
    if existing is None:
        session.add(
            AppMetadata(
                key=KILL_SWITCH_KEY,
                value="true" if settings.kill_switch_default else "false",
            )
        )
        await session.flush()


async def is_kill_switch_active(session: AsyncSession) -> bool:
    row = await session.get(AppMetadata, KILL_SWITCH_KEY)
    return row is not None and row.value.lower() == "true"


async def set_kill_switch(session: AsyncSession, active: bool, reason: str) -> None:
    row = await session.get(AppMetadata, KILL_SWITCH_KEY)
    value = "true" if active else "false"
    if row is None:
        session.add(AppMetadata(key=KILL_SWITCH_KEY, value=value))
    else:
        row.value = value
    session.add(
        CircuitBreakerEvent(
            breaker_type="kill_switch",
            triggered=active,
            reason=reason,
            context_json={"active": active},
        )
    )
    await session.flush()


async def set_asset_kill_switch(
    session: AsyncSession,
    market: str,
    active: bool,
    reason: str,
) -> None:
    key = f"{ASSET_KILL_PREFIX}{market}"
    row = await session.get(AppMetadata, key)
    value = "true" if active else "false"
    if row is None:
        session.add(AppMetadata(key=key, value=value))
    else:
        row.value = value
    session.add(
        CircuitBreakerEvent(
            breaker_type="asset_kill_switch",
            triggered=active,
            reason=reason,
            context_json={"market": market, "active": active},
        )
    )
    await session.flush()


async def is_asset_kill_switch_active(session: AsyncSession, market: str) -> bool:
    row = await session.get(AppMetadata, f"{ASSET_KILL_PREFIX}{market}")
    return row is not None and row.value.lower() == "true"


async def set_strategy_kill_switch(
    session: AsyncSession,
    strategy: str,
    active: bool,
    reason: str,
) -> None:
    key = f"{STRATEGY_KILL_PREFIX}{strategy}"
    row = await session.get(AppMetadata, key)
    value = "true" if active else "false"
    if row is None:
        session.add(AppMetadata(key=key, value=value))
    else:
        row.value = value
    session.add(
        CircuitBreakerEvent(
            breaker_type="strategy_kill_switch",
            triggered=active,
            reason=reason,
            context_json={"strategy": strategy, "active": active},
        )
    )
    await session.flush()


async def is_strategy_kill_switch_active(session: AsyncSession, strategy: str) -> bool:
    row = await session.get(AppMetadata, f"{STRATEGY_KILL_PREFIX}{strategy}")
    return row is not None and row.value.lower() == "true"


def detect_flash_crash(
    candles: list[HistoricalCandle],
    settings: Settings,
) -> CircuitBreakerResult | None:
    if len(candles) < 2:
        return None
    threshold = Decimal(str(settings.flash_crash_threshold_pct))
    recent = candles[-1]
    prior = candles[-2]
    if prior.close <= 0:
        return None
    move = (recent.close - prior.close) / prior.close
    if move <= -threshold:
        return CircuitBreakerResult(
            ok=False,
            reason=f"flash_crash_detected:{move:.2%}",
            breaker_type="flash_crash",
            context={"move_pct": str(move)},
        )
    return None


async def check_circuit_breakers(
    session: AsyncSession,
    settings: Settings,
    *,
    now: datetime | None = None,
    market: str | None = None,
    strategy: str | None = None,
    btc_candles: list[HistoricalCandle] | None = None,
    data_quality_ok: bool = True,
    exchange_healthy: bool = True,
) -> CircuitBreakerResult:
    now = now or datetime.now(UTC)

    if await is_kill_switch_active(session):
        return CircuitBreakerResult(
            ok=False,
            reason="kill_switch_active",
            breaker_type="kill_switch",
        )

    if market and await is_asset_kill_switch_active(session, market):
        return CircuitBreakerResult(
            ok=False,
            reason=f"asset_kill_switch_active:{market}",
            breaker_type="asset_kill_switch",
            context={"market": market},
        )

    if strategy and await is_strategy_kill_switch_active(session, strategy):
        return CircuitBreakerResult(
            ok=False,
            reason=f"strategy_kill_switch_active:{strategy}",
            breaker_type="strategy_kill_switch",
            context={"strategy": strategy},
        )

    if not data_quality_ok:
        return CircuitBreakerResult(
            ok=False,
            reason="data_quality_breaker",
            breaker_type="data_quality",
        )

    if not exchange_healthy:
        return CircuitBreakerResult(
            ok=False,
            reason="exchange_instability_breaker",
            breaker_type="exchange_instability",
        )

    if btc_candles:
        flash = detect_flash_crash(btc_candles, settings)
        if flash is not None:
            return flash

    mark_prices = await _get_mark_prices(session)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = day_start - timedelta(days=day_start.weekday())

    daily_loss = await calculate_period_loss(
        session,
        settings,
        period_date_key=DAILY_BASELINE_DATE_KEY,
        period_value_key=DAILY_BASELINE_VALUE_KEY,
        period_date=day_start.date().isoformat(),
        mark_prices=mark_prices,
    )
    max_daily_loss = Decimal(str(settings.max_daily_loss_eur))
    if daily_loss.pnl_eur <= -max_daily_loss:
        return CircuitBreakerResult(
            ok=False,
            reason=_format_daily_loss_reason(daily_loss, max_daily_loss),
            breaker_type="daily_loss",
            context=_loss_context(daily_loss, max_daily_loss),
        )

    weekly_loss = await calculate_period_loss(
        session,
        settings,
        period_date_key=WEEKLY_BASELINE_DATE_KEY,
        period_value_key=WEEKLY_BASELINE_VALUE_KEY,
        period_date=week_start.date().isoformat(),
        mark_prices=mark_prices,
    )
    max_weekly_loss = Decimal(str(settings.max_weekly_loss_eur))
    if weekly_loss.pnl_eur <= -max_weekly_loss:
        return CircuitBreakerResult(
            ok=False,
            reason=_format_weekly_loss_reason(weekly_loss, max_weekly_loss),
            breaker_type="weekly_loss",
            context=_loss_context(
                weekly_loss,
                max_weekly_loss,
                pnl_key="weekly_pnl_eur",
                limit_key="max_weekly_loss_eur",
            ),
        )

    consecutive_losses = await _count_consecutive_losses(session)
    if consecutive_losses >= settings.max_consecutive_losses:
        return CircuitBreakerResult(
            ok=False,
            reason="max_consecutive_losses_exceeded",
            breaker_type="consecutive_losses",
            context={"consecutive_losses": str(consecutive_losses)},
        )

    return CircuitBreakerResult(ok=True, reason="ok")


class CircuitBreakerService:
    """Evaluate all circuit breakers for paper trading."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def check(self, **kwargs) -> CircuitBreakerResult:
        return await check_circuit_breakers(self._session, self._settings, **kwargs)

    async def can_trade(self, **kwargs) -> bool:
        result = await self.check(**kwargs)
        return result.ok

    async def build_status(self) -> CircuitBreakerStatus:
        from sqlalchemy import select

        global_active = await is_kill_switch_active(self._session)
        asset_keys = await self._session.execute(
            select(AppMetadata).where(AppMetadata.key.like(f"{ASSET_KILL_PREFIX}%"))
        )
        strategy_keys = await self._session.execute(
            select(AppMetadata).where(AppMetadata.key.like(f"{STRATEGY_KILL_PREFIX}%"))
        )
        asset_kills = [
            row.key.replace(ASSET_KILL_PREFIX, "")
            for row in asset_keys.scalars()
            if row.value.lower() == "true"
        ]
        strategy_kills = [
            row.key.replace(STRATEGY_KILL_PREFIX, "")
            for row in strategy_keys.scalars()
            if row.value.lower() == "true"
        ]
        active: list[dict] = []
        if global_active:
            active.append({"type": "global_kill_switch", "active": True})
        for market in asset_kills:
            active.append({"type": "asset_kill_switch", "market": market})
        for strategy in strategy_kills:
            active.append({"type": "strategy_kill_switch", "strategy": strategy})

        ok = not global_active
        explanation = (
            "All circuit breakers clear."
            if ok and not asset_kills and not strategy_kills
            else f"{len(active)} active breaker(s) configured."
        )
        return CircuitBreakerStatus(
            global_kill_switch=global_active,
            active_breakers=tuple(active),
            asset_kill_switches=tuple(asset_kills),
            strategy_kill_switches=tuple(strategy_kills),
            ok=ok,
            explanation=explanation,
        )


async def calculate_period_loss(
    session: AsyncSession,
    settings: Settings,
    *,
    period_date_key: str,
    period_value_key: str,
    period_date: str,
    mark_prices: dict[str, Decimal],
) -> PeriodLossSnapshot:
    current_value = await _portfolio_value(session, settings, mark_prices)
    row_date = await session.get(AppMetadata, period_date_key)
    row_value = await session.get(AppMetadata, period_value_key)

    if row_date is None or row_value is None or row_date.value != period_date:
        await _set_metadata(session, period_date_key, period_date)
        await _set_metadata(session, period_value_key, str(current_value))
        return PeriodLossSnapshot(
            pnl_eur=Decimal("0"),
            baseline_eur=current_value,
            current_value_eur=current_value,
        )

    baseline = Decimal(row_value.value)
    return PeriodLossSnapshot(
        pnl_eur=current_value - baseline,
        baseline_eur=baseline,
        current_value_eur=current_value,
    )


async def calculate_daily_loss(
    session: AsyncSession,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> PeriodLossSnapshot:
    now = now or datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    mark_prices = await _get_mark_prices(session)
    return await calculate_period_loss(
        session,
        settings,
        period_date_key=DAILY_BASELINE_DATE_KEY,
        period_value_key=DAILY_BASELINE_VALUE_KEY,
        period_date=day_start.date().isoformat(),
        mark_prices=mark_prices,
    )


async def _get_mark_prices(session: AsyncSession) -> dict[str, Decimal]:
    snapshots = await get_latest_snapshots(session)
    return {market: Decimal(str(snapshot.last)) for market, snapshot in snapshots.items()}


async def _portfolio_value(
    session: AsyncSession,
    settings: Settings,
    mark_prices: dict[str, Decimal],
) -> Decimal:
    state = await get_portfolio_state(session, settings, mark_prices=mark_prices)
    return state.total_value_eur


async def _set_metadata(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(AppMetadata, key)
    if row is None:
        session.add(AppMetadata(key=key, value=value))
    else:
        row.value = value
    await session.flush()


def _loss_context(
    loss: PeriodLossSnapshot,
    limit: Decimal,
    *,
    pnl_key: str = "daily_pnl_eur",
    limit_key: str = "max_daily_loss_eur",
) -> dict[str, str]:
    return {
        pnl_key: str(loss.pnl_eur),
        "baseline_eur": str(loss.baseline_eur),
        "current_value_eur": str(loss.current_value_eur),
        limit_key: str(limit),
    }


def _format_daily_loss_reason(loss: PeriodLossSnapshot, limit: Decimal) -> str:
    return (
        "max_daily_loss_exceeded: "
        f"daily_pnl_eur={loss.pnl_eur}; "
        f"baseline_eur={loss.baseline_eur}; "
        f"current_value_eur={loss.current_value_eur}; "
        f"limit_eur={limit}"
    )


def _format_weekly_loss_reason(loss: PeriodLossSnapshot, limit: Decimal) -> str:
    return (
        "max_weekly_loss_exceeded: "
        f"weekly_pnl_eur={loss.pnl_eur}; "
        f"baseline_eur={loss.baseline_eur}; "
        f"current_value_eur={loss.current_value_eur}; "
        f"limit_eur={limit}"
    )


async def count_consecutive_losses(session: AsyncSession) -> int:
    return await _count_consecutive_losses(session)


async def _count_consecutive_losses(session: AsyncSession) -> int:
    from sqlalchemy import select

    result = await session.execute(
        select(PaperTrade).order_by(PaperTrade.created_utc.desc()).limit(50)
    )
    losses = 0
    for trade in result.scalars():
        if trade.side != "sell":
            continue
        notional = trade.quantity * trade.price
        trade_pnl = notional - trade.fee_eur
        if trade_pnl < 0:
            losses += 1
        else:
            break
    return losses

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.circuit_breakers import (
    DAILY_BASELINE_DATE_KEY,
    DAILY_BASELINE_VALUE_KEY,
    WEEKLY_BASELINE_DATE_KEY,
    WEEKLY_BASELINE_VALUE_KEY,
    calculate_period_loss,
)
from app.config import Settings
from app.models import AppMetadata
from app.portfolio import get_portfolio_state

PEAK_VALUE_KEY = "portfolio_peak_value_eur"
MONTHLY_BASELINE_DATE_KEY = "paper_monthly_baseline_date"
MONTHLY_BASELINE_VALUE_KEY = "paper_monthly_baseline_eur"


@dataclass(frozen=True)
class DrawdownStatus:
    peak_value_eur: Decimal
    current_value_eur: Decimal
    drawdown_pct: Decimal
    daily_drawdown_pct: Decimal
    weekly_drawdown_pct: Decimal
    monthly_drawdown_pct: Decimal
    position_scale: Decimal
    protection_active: bool
    block_new_entries: bool
    explanation: str
    observed_utc: datetime


class DrawdownProtectionService:
    """Track drawdown across periods and block new entries when thresholds exceeded."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def evaluate(
        self,
        *,
        mark_prices: dict[str, Decimal] | None = None,
    ) -> DrawdownStatus:
        observed = datetime.now(UTC)
        state = await get_portfolio_state(self._session, self._settings, mark_prices=mark_prices)
        peak = await self._update_peak(state.total_value_eur)
        drawdown = (
            max(Decimal("0"), (peak - state.total_value_eur) / peak) if peak > 0 else Decimal("0")
        )

        daily = await self._period_drawdown(
            state.total_value_eur,
            DAILY_BASELINE_DATE_KEY,
            DAILY_BASELINE_VALUE_KEY,
            observed.replace(hour=0, minute=0, second=0, microsecond=0).date().isoformat(),
            mark_prices or {},
        )
        weekly_start = observed - timedelta(days=observed.weekday())
        weekly = await self._period_drawdown(
            state.total_value_eur,
            WEEKLY_BASELINE_DATE_KEY,
            WEEKLY_BASELINE_VALUE_KEY,
            weekly_start.date().isoformat(),
            mark_prices or {},
        )
        monthly = await self._period_drawdown(
            state.total_value_eur,
            MONTHLY_BASELINE_DATE_KEY,
            MONTHLY_BASELINE_VALUE_KEY,
            observed.strftime("%Y-%m"),
            mark_prices or {},
        )

        start = Decimal(str(self._settings.drawdown_protection_start_pct))
        maximum = Decimal(str(self._settings.drawdown_protection_max_pct))
        block_thr = Decimal(str(self._settings.drawdown_block_new_entries_pct))
        floor = Decimal(str(self._settings.drawdown_position_scale_min))

        if drawdown <= start:
            scale = Decimal("1")
            active = False
        elif drawdown >= maximum:
            scale = floor
            active = True
        else:
            ratio = (drawdown - start) / (maximum - start)
            scale = Decimal("1") - (ratio * (Decimal("1") - floor))
            active = True

        block_new = drawdown >= block_thr or daily >= block_thr

        explanation = (
            f"Drawdown peak {drawdown:.2%} (daily {daily:.2%}, weekly {weekly:.2%}, "
            f"monthly {monthly:.2%}); scale {scale:.2f}; "
            f"block_new_entries={block_new}."
        )
        return DrawdownStatus(
            peak_value_eur=peak,
            current_value_eur=state.total_value_eur,
            drawdown_pct=drawdown,
            daily_drawdown_pct=daily,
            weekly_drawdown_pct=weekly,
            monthly_drawdown_pct=monthly,
            position_scale=scale,
            protection_active=active,
            block_new_entries=block_new,
            explanation=explanation,
            observed_utc=observed,
        )

    async def _period_drawdown(
        self,
        current: Decimal,
        date_key: str,
        value_key: str,
        period_date: str,
        mark_prices: dict[str, Decimal],
    ) -> Decimal:
        loss = await calculate_period_loss(
            self._session,
            self._settings,
            period_date_key=date_key,
            period_value_key=value_key,
            period_date=period_date,
            mark_prices=mark_prices,
        )
        if loss.baseline_eur <= 0:
            return Decimal("0")
        drop = max(Decimal("0"), (loss.baseline_eur - current) / loss.baseline_eur)
        return drop

    async def _update_peak(self, current: Decimal) -> Decimal:
        row = await self._session.get(AppMetadata, PEAK_VALUE_KEY)
        if row is None or Decimal(row.value) < current:
            value = str(current)
            if row is None:
                self._session.add(AppMetadata(key=PEAK_VALUE_KEY, value=value))
            else:
                row.value = value
            await self._session.flush()
            return current
        return Decimal(row.value)

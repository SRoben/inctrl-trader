from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings


@dataclass(frozen=True)
class CalendarWindow:
    in_sensitive_window: bool
    active_events: tuple[dict, ...]
    explanation: str


@dataclass(frozen=True)
class MarketCalendarStatus:
    crypto_status: str
    us_equities_status: str
    eu_equities_status: str
    observed_utc: datetime
    timezone: str
    notes: str


class MarketCalendarService:
    """Approximate session awareness in Europe/Amsterdam timezone."""

    NOTES = (
        "Session times are approximate and do not reflect official exchange holidays "
        "or early closes. Use for context only."
    )

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._tz = ZoneInfo(settings.default_timezone)

    def session_status(self, *, now: datetime | None = None) -> MarketCalendarStatus:
        now = now or datetime.now(UTC)
        local = now.astimezone(self._tz)
        observed = now

        us_open = local.replace(hour=15, minute=30, second=0, microsecond=0)
        us_close = local.replace(hour=22, minute=0, second=0, microsecond=0)
        eu_open = local.replace(hour=9, minute=0, second=0, microsecond=0)
        eu_close = local.replace(hour=17, minute=30, second=0, microsecond=0)

        us_status = "open" if us_open <= local <= us_close and local.weekday() < 5 else "closed"
        eu_status = "open" if eu_open <= local <= eu_close and local.weekday() < 5 else "closed"

        return MarketCalendarStatus(
            crypto_status="always_open",
            us_equities_status=f"approximate_{us_status}",
            eu_equities_status=f"approximate_{eu_status}",
            observed_utc=observed,
            timezone=self._settings.default_timezone,
            notes=self.NOTES,
        )

    async def add_event(
        self,
        *,
        region: str,
        title: str,
        event_start_utc: datetime,
        event_end_utc: datetime | None,
        impact_level: str,
        payload_json: dict | None = None,
    ):
        from app.models import MarketCalendarEvent

        region = region.lower().strip()
        if region not in {"crypto", "us", "eu"}:
            raise ValueError(f"unsupported calendar region: {region}")

        row = MarketCalendarEvent(
            region=region,
            title=title,
            event_start_utc=event_start_utc,
            event_end_utc=event_end_utc,
            impact_level=impact_level,
            payload_json=payload_json or {},
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def evaluate_window(
        self,
        *,
        now: datetime | None = None,
        lookahead_hours: int = 24,
    ):
        from app.models import MarketCalendarEvent

        now = now or datetime.now(UTC)
        horizon = now + timedelta(hours=lookahead_hours)
        rows = await self._session.execute(
            select(MarketCalendarEvent).where(
                MarketCalendarEvent.event_start_utc <= horizon,
            )
        )
        active: list[dict] = []
        for event in rows.scalars():
            end = event.event_end_utc or event.event_start_utc + timedelta(hours=1)
            if event.event_start_utc <= horizon and end >= now:
                active.append(
                    {
                        "region": event.region,
                        "title": event.title,
                        "impact_level": event.impact_level,
                        "event_start_utc": event.event_start_utc.isoformat(),
                    }
                )

        in_window = len(active) > 0
        explanation = (
            f"{len(active)} calendar event(s) in sensitive window."
            if in_window
            else "No sensitive calendar events in current window."
        )
        return CalendarWindow(
            in_sensitive_window=in_window,
            active_events=tuple(active),
            explanation=explanation,
        )

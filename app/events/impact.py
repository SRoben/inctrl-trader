"""Aggregate historical price impacts by event type and asset."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.events.store import HistoricalEventStore
from app.events.taxonomy import normalize_event_type


@dataclass(frozen=True)
class EventImpactStats:
    event_type: str
    asset: str
    samples: int
    avg_return_1d: Decimal | None
    avg_return_7d: Decimal | None
    avg_return_30d: Decimal | None
    win_rate: Decimal
    loss_rate: Decimal
    avg_drawdown: Decimal | None
    confidence: Decimal
    explanation: str

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "asset": self.asset,
            "samples": self.samples,
            "avg_return_1d": str(self.avg_return_1d) if self.avg_return_1d is not None else None,
            "avg_return_7d": str(self.avg_return_7d) if self.avg_return_7d is not None else None,
            "avg_return_30d": str(self.avg_return_30d) if self.avg_return_30d is not None else None,
            "win_rate": str(self.win_rate),
            "loss_rate": str(self.loss_rate),
            "avg_drawdown": str(self.avg_drawdown) if self.avg_drawdown is not None else None,
            "confidence": str(self.confidence),
            "explanation": self.explanation,
        }


class EventImpactEngine:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._store = HistoricalEventStore(session)

    async def calculate(
        self,
        event_type: str,
        *,
        asset: str,
        horizon_days: int = 7,
    ) -> EventImpactStats:
        event_type = normalize_event_type(event_type)
        pairs = await self._store.list_impacts_for_type(event_type, asset=asset)

        returns_1d: list[Decimal] = []
        returns_7d: list[Decimal] = []
        returns_30d: list[Decimal] = []
        drawdowns: list[Decimal] = []
        wins = 0
        losses = 0

        for _event, impact in pairs:
            if impact.return_1d is not None:
                returns_1d.append(impact.return_1d)
            if impact.return_7d is not None:
                returns_7d.append(impact.return_7d)
            if impact.return_30d is not None:
                returns_30d.append(impact.return_30d)
            if impact.drawdown is not None:
                drawdowns.append(impact.drawdown)

            primary = _pick_return(impact, horizon_days)
            if primary is not None:
                if primary >= 0:
                    wins += 1
                else:
                    losses += 1

        samples = max(len(pairs), wins + losses)
        min_samples = self._settings.event_impact_min_samples
        confidence = _impact_confidence(samples, min_samples)

        avg_7d = _average(returns_7d)
        explanation = (
            f"{samples} historical impact sample(s) for {event_type} on {asset}. "
            f"Confidence {confidence:.2f} (min samples {min_samples})."
        )
        if samples == 0:
            explanation = f"No stored impacts for {event_type} on {asset}."

        return EventImpactStats(
            event_type=event_type,
            asset=asset,
            samples=samples,
            avg_return_1d=_average(returns_1d),
            avg_return_7d=avg_7d,
            avg_return_30d=_average(returns_30d),
            win_rate=_rate(wins, samples),
            loss_rate=_rate(losses, samples),
            avg_drawdown=_average(drawdowns),
            confidence=confidence,
            explanation=explanation,
        )


def _pick_return(impact, horizon_days: int) -> Decimal | None:
    if horizon_days <= 1:
        return impact.return_1d
    if horizon_days <= 7:
        return impact.return_7d
    return impact.return_30d


def _average(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _rate(count: int, total: int) -> Decimal:
    if total <= 0:
        return Decimal("0")
    return (Decimal(count) / Decimal(total)).quantize(Decimal("0.0001"))


def _impact_confidence(samples: int, min_samples: int) -> Decimal:
    if samples <= 0:
        return Decimal("0")
    ratio = min(Decimal("1"), Decimal(samples) / Decimal(max(min_samples, 1)))
    return ratio.quantize(Decimal("0.0001"))

"""Synthesize historical event intelligence for ranking and analytics."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.events.classifier import ClassifiedEvent
from app.events.impact import EventImpactEngine
from app.events.similarity import EventSimilarityEngine
from app.events.taxonomy import normalize_event_type


@dataclass(frozen=True)
class EventIntelligence:
    event_type: str
    asset: str
    historical_confidence: Decimal
    expected_direction: str
    expected_strength: str
    expected_horizon_days: int
    avg_return: Decimal | None
    win_rate: Decimal
    samples: int
    event_support_score: Decimal
    similar_count: int
    explanation: str

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "asset": self.asset,
            "historical_confidence": str(self.historical_confidence),
            "expected_direction": self.expected_direction,
            "expected_strength": self.expected_strength,
            "expected_horizon_days": self.expected_horizon_days,
            "avg_return": str(self.avg_return) if self.avg_return is not None else None,
            "win_rate": str(self.win_rate),
            "samples": self.samples,
            "event_support_score": str(self.event_support_score),
            "similar_count": self.similar_count,
            "explanation": self.explanation,
        }


class EventIntelligenceService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._similarity = EventSimilarityEngine(session, settings)
        self._impact = EventImpactEngine(session, settings)

    async def analyze(
        self,
        current: ClassifiedEvent,
        *,
        asset: str,
        horizon_days: int | None = None,
    ) -> EventIntelligence:
        horizon = horizon_days or self._settings.event_intelligence_horizon_days
        event_type = normalize_event_type(current.event_type)
        similar = await self._similarity.find_similar(current)
        impact = await self._impact.calculate(event_type, asset=asset, horizon_days=horizon)

        avg_return = impact.avg_return_7d
        direction = _direction_from_return(avg_return)
        strength = _strength_from_return(avg_return, self._settings)
        historical_confidence = _blend_confidence(
            impact.confidence,
            similar[0].confidence if similar else Decimal("0"),
        )
        support = _event_support_score(direction, historical_confidence, impact.samples)

        explanation = (
            f"Historically similar {event_type} events for {asset}: "
            f"{impact.samples} impact sample(s), {len(similar)} similarity match(es). "
        )
        if avg_return is not None:
            explanation += (
                f"Average {horizon}d return {avg_return:.2f}% with win rate {impact.win_rate:.2f}. "
            )
        explanation += _direction_explanation(event_type, direction, strength)

        return EventIntelligence(
            event_type=event_type,
            asset=asset,
            historical_confidence=historical_confidence,
            expected_direction=direction,
            expected_strength=strength,
            expected_horizon_days=horizon,
            avg_return=avg_return,
            win_rate=impact.win_rate,
            samples=impact.samples,
            event_support_score=support,
            similar_count=len(similar),
            explanation=explanation,
        )


def apply_historical_adjustments(
    settings: Settings,
    *,
    catalyst_score: Decimal,
    narrative_strength: Decimal,
    historical_evidence: Decimal,
    intelligence: EventIntelligence | None,
) -> tuple[Decimal, Decimal, Decimal, str | None]:
    """Adjust scores within configured caps — never bypasses risk."""
    if intelligence is None or intelligence.samples <= 0:
        return catalyst_score, narrative_strength, historical_evidence, None

    catalyst_delta = Decimal("0")
    narrative_delta = Decimal("0")
    evidence_delta = Decimal("0")

    max_catalyst = Decimal(str(settings.event_catalyst_adjustment_max))
    max_narrative = Decimal(str(settings.event_narrative_adjustment_max))
    max_evidence = Decimal(str(settings.event_evidence_adjustment_max))

    magnitude = intelligence.event_support_score
    if intelligence.expected_direction == "bullish":
        catalyst_delta = magnitude * max_catalyst
        narrative_delta = magnitude * max_narrative
        evidence_delta = magnitude * max_evidence
    elif intelligence.expected_direction == "bearish":
        catalyst_delta = -(magnitude * max_catalyst)
        narrative_delta = -(magnitude * max_narrative)
        evidence_delta = -(magnitude * max_evidence)

    new_catalyst = _clamp_score(catalyst_score + catalyst_delta)
    new_narrative = _clamp_score(narrative_strength + narrative_delta)
    new_evidence = _clamp_score(historical_evidence + evidence_delta)
    note = (
        f"Historical {intelligence.event_type} adjustment "
        f"({intelligence.expected_direction}, support {intelligence.event_support_score:.2f})."
    )
    return new_catalyst, new_narrative, new_evidence, note


def _direction_from_return(avg_return: Decimal | None) -> str:
    if avg_return is None:
        return "neutral"
    if avg_return > Decimal("0.5"):
        return "bullish"
    if avg_return < Decimal("-0.5"):
        return "bearish"
    return "neutral"


def _strength_from_return(avg_return: Decimal | None, settings: Settings) -> str:
    if avg_return is None:
        return "weak"
    threshold = Decimal(str(settings.event_intelligence_moderate_move_pct))
    if abs(avg_return) >= threshold * 2:
        return "strong"
    if abs(avg_return) >= threshold:
        return "moderate"
    return "weak"


def _blend_confidence(impact_conf: Decimal, similarity_conf: Decimal) -> Decimal:
    return min(
        Decimal("1"),
        ((impact_conf * Decimal("0.65")) + (similarity_conf * Decimal("0.35"))).quantize(
            Decimal("0.0001")
        ),
    )


def _event_support_score(direction: str, confidence: Decimal, samples: int) -> Decimal:
    if samples <= 0 or direction == "neutral":
        return Decimal("0")
    return min(Decimal("1"), confidence).quantize(Decimal("0.0001"))


def _direction_explanation(event_type: str, direction: str, strength: str) -> str:
    if direction == "neutral":
        return f"No strong directional bias from historical {event_type} data."
    return (
        f"Historically similar {event_type} events imply {strength} "
        f"{direction} pressure on risk assets."
    )


def _clamp_score(value: Decimal) -> Decimal:
    return max(Decimal("0"), min(Decimal("100"), value))

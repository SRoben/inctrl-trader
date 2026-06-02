"""Find historically similar events to a current classification."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.events.classifier import ClassifiedEvent
from app.events.store import HistoricalEventStore, StoredEvent
from app.events.taxonomy import normalize_event_type


@dataclass(frozen=True)
class SimilarEventMatch:
    event_id: str
    event_type: str
    headline: str
    region: str
    event_timestamp: str
    similarity_score: Decimal
    confidence: Decimal
    match_reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "headline": self.headline,
            "region": self.region,
            "event_timestamp": self.event_timestamp,
            "similarity_score": str(self.similarity_score),
            "confidence": str(self.confidence),
            "match_reasons": list(self.match_reasons),
        }


class EventSimilarityEngine:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._store = HistoricalEventStore(session)

    async def find_similar(
        self,
        current: ClassifiedEvent,
        *,
        limit: int | None = None,
    ) -> list[SimilarEventMatch]:
        limit = limit or self._settings.event_similarity_result_limit
        candidates = await self._store.list_events(limit=500)
        scored: list[SimilarEventMatch] = []

        for event in candidates:
            score, reasons = _score_similarity(current, event)
            if score < Decimal(str(self._settings.event_similarity_min_score)):
                continue
            confidence = _match_confidence(score, event)
            scored.append(
                SimilarEventMatch(
                    event_id=str(event.id),
                    event_type=event.event_type,
                    headline=event.headline,
                    region=event.region,
                    event_timestamp=event.event_timestamp.isoformat(),
                    similarity_score=score,
                    confidence=confidence,
                    match_reasons=reasons,
                )
            )

        scored.sort(key=lambda item: item.similarity_score, reverse=True)
        return scored[:limit]


def _score_similarity(
    current: ClassifiedEvent, historical: StoredEvent
) -> tuple[Decimal, tuple[str, ...]]:
    reasons: list[str] = []
    score = Decimal("0")

    if normalize_event_type(current.event_type) == historical.event_type:
        score += Decimal("0.55")
        reasons.append("exact_type_match")

    if current.region == historical.region:
        score += Decimal("0.20")
        reasons.append("region_match")
    elif current.region == "global" or historical.region == "global":
        score += Decimal("0.10")
        reasons.append("partial_region_match")

    hist_tags = {
        str(tag).lower()
        for tag in historical.metadata_json.get("narrative_tags", [])
    }
    for tag in current.narrative_tags:
        if tag in hist_tags:
            score += Decimal("0.15")
            reasons.append(f"narrative_match:{tag}")
            break

    if current.headline and historical.headline:
        current_words = set(current.headline.lower().split())
        hist_words = set(historical.headline.lower().split())
        overlap = len(current_words & hist_words)
        if overlap >= 3:
            score += Decimal("0.10")
            reasons.append("headline_overlap")

    return min(Decimal("1"), score), tuple(reasons)


def _match_confidence(score: Decimal, event: StoredEvent) -> Decimal:
    impact_count = len(event.metadata_json.get("impacts", [])) or 1
    sample_hint = Decimal(str(impact_count))
    sample_weight = min(sample_hint, Decimal("10")) / Decimal("10") * Decimal("0.3")
    blended = (score * Decimal("0.7")) + sample_weight
    return min(Decimal("1"), blended.quantize(Decimal("0.0001")))

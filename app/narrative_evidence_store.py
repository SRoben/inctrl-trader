from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NarrativeEvidence


@dataclass(frozen=True)
class StoredEvidence:
    id: str
    narrative_id: str
    market: str


class NarrativeEvidenceStore:
    """Persist narrative evidence for audit and analytics."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def store(
        self,
        *,
        narrative_id: str,
        market: str,
        timeframe: str,
        conviction_score: Decimal,
        expected_growth_score: Decimal,
        relative_strength: Decimal,
        catalyst_score: Decimal,
        narrative_strength: Decimal,
        liquidity_score: Decimal,
        historical_evidence_score: Decimal,
        risk_score: Decimal,
        blocked: bool,
        explanation: str,
        evidence_json: dict,
    ) -> StoredEvidence:
        row = NarrativeEvidence(
            narrative_id=narrative_id,
            market=market,
            timeframe=timeframe,
            conviction_score=conviction_score,
            expected_growth_score=expected_growth_score,
            relative_strength=relative_strength,
            catalyst_score=catalyst_score,
            narrative_strength=narrative_strength,
            liquidity_score=liquidity_score,
            historical_evidence_score=historical_evidence_score,
            risk_score=risk_score,
            blocked=blocked,
            explanation=explanation,
            evidence_json=evidence_json,
        )
        self._session.add(row)
        await self._session.flush()
        return StoredEvidence(
            id=str(row.id),
            narrative_id=narrative_id,
            market=market,
        )

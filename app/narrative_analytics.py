from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NarrativeEvidence


@dataclass(frozen=True)
class NarrativeAnalyticsSummary:
    narrative_id: str
    count: int
    avg_conviction: Decimal
    avg_expected_growth: Decimal
    blocked_count: int


class NarrativeAnalyticsService:
    """Aggregate narrative evidence for reporting."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def summarize(self, limit: int = 200) -> dict:
        rows = await self._session.execute(
            select(NarrativeEvidence)
            .order_by(NarrativeEvidence.created_utc.desc())
            .limit(limit)
        )
        evidence = list(rows.scalars())
        by_narrative: dict[str, list[NarrativeEvidence]] = {}
        for row in evidence:
            by_narrative.setdefault(row.narrative_id, []).append(row)

        summaries: list[dict] = []
        for narrative_id, items in sorted(by_narrative.items()):
            avg_conviction = sum(i.conviction_score for i in items) / Decimal(len(items))
            avg_growth = sum(i.expected_growth_score for i in items) / Decimal(len(items))
            blocked = sum(1 for i in items if i.blocked)
            summaries.append(
                {
                    "narrative_id": narrative_id,
                    "sample_count": len(items),
                    "avg_conviction": str(avg_conviction),
                    "avg_expected_growth": str(avg_growth),
                    "blocked_count": blocked,
                }
            )

        return {
            "total_records": len(evidence),
            "narratives": summaries,
            "objective": (
                "Maximize expected portfolio growth while maintaining high survival probability. "
                "Cash is a valid position."
            ),
        }

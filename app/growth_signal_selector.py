from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.decisions import SignalCandidate
from app.market_data import get_latest_snapshots
from app.opportunity_ranking import OpportunityRankingEngine
from app.portfolio_objective import OBJECTIVE
from app.trade_frequency_controller import RankedOpportunity, TradeFrequencyController


@dataclass(frozen=True)
class GrowthSignalSelection:
    candidate: SignalCandidate | None
    reason: str
    explanation: str
    top_opportunity: RankedOpportunity | None
    actionable_count: int
    idle_allowed: bool


@dataclass(frozen=True)
class GrowthSignalSelectionResult:
    selection: GrowthSignalSelection
    rank_result: dict


async def select_growth_ranked_candidate(
    session: AsyncSession,
    settings: Settings,
    *,
    allowed_markets: set[str] | None = None,
) -> GrowthSignalSelectionResult:
    """Pick at most one high-conviction opportunity by expected growth — not trade count."""
    engine = OpportunityRankingEngine(session, settings)
    rank_result = await engine.rank_opportunities(persist=False)
    opportunities = _parse_ranked(rank_result["ranked"])
    if allowed_markets is not None:
        opportunities = [opp for opp in opportunities if opp.market in allowed_markets]

    frequency = TradeFrequencyController(settings).evaluate(opportunities)

    if frequency.action == "idle" or frequency.top_opportunity is None:
        diagnosis = rank_result.get("no_opportunity_diagnosis", {})
        diag_explanation = diagnosis.get("explanation", frequency.explanation)
        return GrowthSignalSelectionResult(
            selection=GrowthSignalSelection(
                candidate=None,
                reason=diagnosis.get("primary_reason", "insufficient_conviction"),
                explanation=(
                    f"{diag_explanation} "
                    f"Objective: {OBJECTIVE.primary}; zero trades is valid."
                ),
                top_opportunity=None,
                actionable_count=frequency.actionable_count,
                idle_allowed=True,
            ),
            rank_result=rank_result,
        )

    top = frequency.top_opportunity
    snapshots = await get_latest_snapshots(session)
    snapshot = snapshots.get(top.market)
    if snapshot is None:
        return GrowthSignalSelectionResult(
            selection=GrowthSignalSelection(
                candidate=None,
                reason="missing_market_snapshot",
                explanation=f"No snapshot for ranked market {top.market}.",
                top_opportunity=top,
                actionable_count=frequency.actionable_count,
                idle_allowed=True,
            ),
            rank_result=rank_result,
        )

    confidence = (top.conviction_score / Decimal("100")).quantize(Decimal("0.000001"))
    candidate = SignalCandidate(
        market=top.market,
        side="buy",
        confidence_score=confidence,
        reason="expected_growth_ranked",
        expected_price=Decimal(snapshot.ask),
    )
    explanation = (
        f"Selected {top.market} as single high-conviction candidate "
        f"(conviction {top.conviction_score:.1f}, "
        f"expected growth {top.expected_growth_score:.1f}). "
        f"{frequency.actionable_count} market(s) exceeded threshold; "
        "one trade preferred over many mediocre entries. "
        f"{frequency.explanation}"
    )
    return GrowthSignalSelectionResult(
        selection=GrowthSignalSelection(
            candidate=candidate,
            reason="expected_growth_ranked",
            explanation=explanation,
            top_opportunity=top,
            actionable_count=frequency.actionable_count,
            idle_allowed=True,
        ),
        rank_result=rank_result,
    )


def _parse_ranked(ranked: list[dict]) -> list[RankedOpportunity]:
    return [
        RankedOpportunity(
            market=item["market"],
            narrative_id=item["components"]["narrative_id"],
            conviction_score=Decimal(item["conviction_score"]),
            expected_growth_score=Decimal(item["expected_growth_score"]),
            blocked=item["blocked"],
            explanation=item["explanation"],
            components=item["components"],
        )
        for item in ranked
    ]

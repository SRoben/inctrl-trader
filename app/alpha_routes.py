from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.decision_analytics import DecisionAnalyticsService
from app.models import NarrativeEvidence
from app.narrative_analytics import NarrativeAnalyticsService
from app.opportunity_ranking import OpportunityRankingEngine
from app.portfolio_objective import objective_to_dict

router = APIRouter(tags=["alpha"])


@router.get("/objective")
async def get_portfolio_objective() -> dict[str, Any]:
    return objective_to_dict()


@router.get("/opportunities/ranked")
async def get_ranked_opportunities(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    persist: Annotated[bool, Query()] = True,
) -> dict[str, Any]:
    engine = OpportunityRankingEngine(session, settings)
    result = await engine.rank_opportunities(persist=persist)
    result["candidate_diagnostics"] = DecisionAnalyticsService(
        session, settings
    ).candidate_diagnostics_preview(result)
    return result


@router.get("/narratives/opportunities")
async def get_narrative_opportunities(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    engine = OpportunityRankingEngine(session, settings)
    result = await engine.rank_opportunities(persist=False)
    by_narrative: dict[str, list[dict]] = {}
    for opp in result["ranked"]:
        narrative_id = opp["components"]["narrative_id"]
        by_narrative.setdefault(narrative_id, []).append(opp)
    return {
        "narratives": [
            {
                "narrative_id": narrative_id,
                "opportunities": opps,
                "count": len(opps),
            }
            for narrative_id, opps in sorted(by_narrative.items())
        ],
        "trade_frequency": result["trade_frequency"],
    }


@router.get("/narratives/evidence")
async def get_narrative_evidence(
    session: Annotated[AsyncSession, Depends(get_session)],
    market: Annotated[str | None, Query()] = None,
    narrative_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    query = select(NarrativeEvidence).order_by(NarrativeEvidence.created_utc.desc()).limit(limit)
    if market:
        query = query.where(NarrativeEvidence.market == market)
    if narrative_id:
        query = query.where(NarrativeEvidence.narrative_id == narrative_id)

    rows = await session.execute(query)
    records = [
        {
            "narrative_id": row.narrative_id,
            "market": row.market,
            "timeframe": row.timeframe,
            "conviction_score": str(row.conviction_score),
            "expected_growth_score": str(row.expected_growth_score),
            "relative_strength": str(row.relative_strength),
            "catalyst_score": str(row.catalyst_score),
            "narrative_strength": str(row.narrative_strength),
            "liquidity_score": str(row.liquidity_score),
            "historical_evidence_score": str(row.historical_evidence_score),
            "risk_score": str(row.risk_score),
            "blocked": row.blocked,
            "explanation": row.explanation,
            "evidence_json": row.evidence_json,
            "created_utc": row.created_utc.isoformat(),
        }
        for row in rows.scalars()
    ]

    analytics = NarrativeAnalyticsService(session)
    summary = await analytics.summarize(limit=limit)

    return {
        "records": records,
        "analytics": summary,
    }


@router.get("/signals/top")
async def get_top_signals(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> dict[str, Any]:
    engine = OpportunityRankingEngine(session, settings)
    result = await engine.rank_opportunities(persist=False)
    ranked = result["ranked"][:limit]
    trade_frequency = result["trade_frequency"]

    signals = [
        {
            "market": opp["market"],
            "narrative_id": opp["components"]["narrative_id"],
            "conviction_score": opp["conviction_score"],
            "expected_growth_score": opp["expected_growth_score"],
            "explanation": opp["explanation"],
            "ranking_basis": "expected_growth",
        }
        for opp in ranked
    ]

    return {
        "signals": signals,
        "action": trade_frequency["action"],
        "explanation": trade_frequency["explanation"],
        "idle_allowed": trade_frequency["idle_allowed"],
        "generation_metrics": result.get("generation_metrics"),
        "no_opportunity_diagnosis": result.get("no_opportunity_diagnosis"),
        "note": "Deterministic ranking for financial independence — not live execution.",
    }

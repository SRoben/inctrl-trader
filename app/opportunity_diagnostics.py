"""Diagnose why opportunities are absent and measure generation funnel."""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class OpportunityFunnel:
    universe_count: int = 0
    data_quality_blocked: int = 0
    missing_snapshot: int = 0
    weak_conviction: int = 0
    rug_risk_blocked: int = 0
    narrative_budget_blocked: int = 0
    evaluated: int = 0
    passed_filters: int = 0
    after_risk_intel: int = 0
    actionable: int = 0
    exclusion_details: dict[str, list[str]] = field(default_factory=dict)

    def record(self, market: str, reason: str) -> None:
        self.exclusion_details.setdefault(reason, []).append(market)

    def to_dict(self) -> dict:
        return {
            "universe_count": self.universe_count,
            "evaluated": self.evaluated,
            "passed_filters": self.passed_filters,
            "after_risk_intel": self.after_risk_intel,
            "actionable": self.actionable,
            "excluded": {
                "data_quality_blocked": self.data_quality_blocked,
                "missing_snapshot": self.missing_snapshot,
                "weak_conviction": self.weak_conviction,
                "rug_risk_blocked": self.rug_risk_blocked,
                "narrative_budget_blocked": self.narrative_budget_blocked,
            },
            "exclusion_details": {
                reason: markets for reason, markets in self.exclusion_details.items()
            },
        }


@dataclass(frozen=True)
class NoOpportunityDiagnosis:
    has_opportunities: bool
    primary_reason: str
    reasons: tuple[str, ...]
    explanation: str
    recommendations: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "has_opportunities": self.has_opportunities,
            "primary_reason": self.primary_reason,
            "reasons": list(self.reasons),
            "explanation": self.explanation,
            "recommendations": list(self.recommendations),
        }


def diagnose_no_opportunities(
    *,
    funnel: OpportunityFunnel,
    global_dq_ok: bool,
    global_dq_reason: str | None,
    trading_gate_can_trade: bool,
    trading_gate_reason: str,
    min_conviction: float,
    top_conviction: Decimal | None = None,
    top_growth: Decimal | None = None,
) -> NoOpportunityDiagnosis:
    reasons: list[str] = []
    recommendations: list[str] = []

    if not global_dq_ok:
        reasons.append(f"global_data_quality:{global_dq_reason}")
        recommendations.append("Run market harvest and verify BTC/ETH benchmark snapshots.")

    if not trading_gate_can_trade:
        reasons.append(f"trading_gate:{trading_gate_reason}")
        recommendations.append("Review /risk/status and resolve active circuit breakers.")

    if funnel.data_quality_blocked > 0:
        reasons.append(f"data_quality_per_market:{funnel.data_quality_blocked}")
        recommendations.append("Check /data-quality/status for per-market blocks.")

    if funnel.missing_snapshot > 0:
        reasons.append(f"missing_snapshots:{funnel.missing_snapshot}")
        recommendations.append("POST /market/harvest/run to refresh market data.")

    if funnel.rug_risk_blocked > 0:
        reasons.append(f"rug_risk:{funnel.rug_risk_blocked}")

    if funnel.narrative_budget_blocked > 0:
        reasons.append(f"narrative_budget:{funnel.narrative_budget_blocked}")

    if funnel.weak_conviction > 0:
        reasons.append(f"weak_conviction:{funnel.weak_conviction}")
        if top_conviction is not None:
            recommendations.append(
                f"Best conviction {top_conviction:.1f} below threshold {min_conviction:.0f}; "
                "cash is valid until setup improves."
            )

    if funnel.passed_filters > 0 and funnel.after_risk_intel == 0:
        reasons.append("risk_intelligence_reduced_all")
        recommendations.append(
            "Regime/macro/correlation reduced scores; review /risk/intelligence."
        )

    if funnel.after_risk_intel > 0 and funnel.actionable == 0:
        reasons.append("below_min_conviction_after_ranking")
        recommendations.append(
            f"No market exceeds min conviction {min_conviction:.0f}; idle is optimal."
        )

    has_opportunities = funnel.actionable > 0

    if has_opportunities:
        return NoOpportunityDiagnosis(
            has_opportunities=True,
            primary_reason="ok",
            reasons=("ok",),
            explanation=f"{funnel.actionable} actionable opportunity(ies) available.",
            recommendations=(),
        )

    if not reasons:
        reasons.append("no_markets_in_universe")
        primary = "no_markets_in_universe"
        explanation = "No markets configured in asset universe."
    elif funnel.weak_conviction == funnel.evaluated and funnel.evaluated > 0:
        primary = "insufficient_conviction"
        explanation = (
            f"All {funnel.evaluated} evaluated market(s) have conviction below "
            f"{min_conviction:.0f}. Zero trades is valid — cash preserves capital."
        )
    elif not global_dq_ok:
        primary = global_dq_reason or "global_data_quality"
        explanation = (
            f"Global data quality block ({primary}) prevents opportunity generation."
        )
    elif not trading_gate_can_trade:
        primary = trading_gate_reason
        explanation = f"Trading gate closed: {trading_gate_reason}."
    else:
        primary = reasons[0].split(":")[0]
        explanation = (
            f"No actionable opportunities from {funnel.universe_count} universe market(s). "
            f"Evaluated {funnel.evaluated}, passed filters {funnel.passed_filters}, "
            f"after risk intel {funnel.after_risk_intel}. "
            "Cash/idle is a valid allocation."
        )

    if top_growth is not None and top_conviction is not None:
        explanation += (
            f" Best candidate: conviction {top_conviction:.1f}, "
            f"expected growth {top_growth:.1f}."
        )

    return NoOpportunityDiagnosis(
        has_opportunities=False,
        primary_reason=primary,
        reasons=tuple(reasons),
        explanation=explanation,
        recommendations=tuple(recommendations) if recommendations else (
            "Remaining in cash is valid until expected growth exceeds thresholds.",
        ),
    )

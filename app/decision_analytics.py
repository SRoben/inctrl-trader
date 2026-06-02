"""Persist and summarize decision-level diagnostics for paper trading."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.growth_signal_selector import GrowthSignalSelection
from app.models import DecisionAnalytics, DecisionCandidateDiagnostic
from app.paper_run_guard import PaperRunGuardResult
from app.secrets_safety import sanitize_mapping


@dataclass(frozen=True)
class CandidateDiagnosticRecord:
    decision_id: str
    market: str
    final_score: Decimal
    required_score: Decimal
    score_gap: Decimal
    rank: int
    action: str
    top_positive_factors: dict
    top_negative_factors: dict
    blocking_reasons: list[str]
    explanation: str
    historical_confidence: Decimal | None = None
    event_support_score: Decimal | None = None
    event_sample_count: int | None = None

    def to_dict(self) -> dict:
        return {
            "decision_id": self.decision_id,
            "market": self.market,
            "final_score": str(self.final_score),
            "required_score": str(self.required_score),
            "score_gap": str(self.score_gap),
            "rank": self.rank,
            "action": self.action,
            "top_positive_factors": self.top_positive_factors,
            "top_negative_factors": self.top_negative_factors,
            "blocking_reasons": self.blocking_reasons,
            "explanation": self.explanation,
            "historical_confidence": (
                str(self.historical_confidence)
                if self.historical_confidence is not None
                else None
            ),
            "event_support_score": (
                str(self.event_support_score)
                if self.event_support_score is not None
                else None
            ),
            "event_sample_count": self.event_sample_count,
        }


class DecisionAnalyticsService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def record_decision(
        self,
        *,
        decision_id: str,
        correlation_id: str,
        status: str,
        reason: str,
        guard_result: PaperRunGuardResult | None = None,
        rank_result: dict | None = None,
        selection: GrowthSignalSelection | None = None,
        market: str | None = None,
    ) -> DecisionAnalytics:
        required = Decimal(str(self._settings.alpha_min_conviction_score))
        candidates = self.build_candidate_diagnostics(decision_id, rank_result, required)
        top = self._closest_candidate(candidates)
        explanation = self._build_explanation(
            status=status,
            reason=reason,
            required=required,
            top=top,
            rank_result=rank_result,
            guard_result=guard_result,
            selection=selection,
            candidates=candidates,
        )

        blocked_count = sum(1 for c in candidates if c.action == "blocked")
        rejected_count = sum(
            1 for c in candidates if c.action in {"below_threshold", "rejected"}
        )
        event_summary = _event_evidence_summary(rank_result, top)

        row = DecisionAnalytics(
            decision_id=decision_id,
            correlation_id=correlation_id,
            status=status,
            reason=reason,
            top_candidate_market=top.market if top else None,
            top_candidate_score=top.final_score if top else None,
            required_score=required,
            score_gap=top.score_gap if top else None,
            rejected_candidates_count=rejected_count,
            blocked_candidates_count=blocked_count,
            historical_confidence=event_summary.get("historical_confidence"),
            event_support_score=event_summary.get("event_support_score"),
            event_sample_count=event_summary.get("event_sample_count"),
            data_quality_summary=self._data_quality_summary(rank_result, guard_result),
            macro_summary=self._macro_summary(rank_result, guard_result),
            regime_summary=self._regime_summary(rank_result, guard_result),
            risk_summary=self._risk_summary(rank_result, guard_result),
            allocation_summary=self._allocation_summary(rank_result, selection),
            explanation=explanation,
        )
        self._session.add(row)
        for candidate in candidates:
            self._session.add(
                DecisionCandidateDiagnostic(
                    decision_id=candidate.decision_id,
                    market=candidate.market,
                    final_score=candidate.final_score,
                    required_score=candidate.required_score,
                    score_gap=candidate.score_gap,
                    rank=candidate.rank,
                    action=candidate.action,
                    top_positive_factors=candidate.top_positive_factors,
                    top_negative_factors=candidate.top_negative_factors,
                    blocking_reasons=candidate.blocking_reasons,
                    historical_confidence=candidate.historical_confidence,
                    event_support_score=candidate.event_support_score,
                    event_sample_count=candidate.event_sample_count,
                    explanation=candidate.explanation,
                )
            )
        await self._session.flush()
        return row

    def build_candidate_diagnostics(
        self,
        decision_id: str,
        rank_result: dict | None,
        required_score: Decimal | None = None,
    ) -> list[CandidateDiagnosticRecord]:
        if not rank_result:
            return []
        required = required_score or Decimal(str(self._settings.alpha_min_conviction_score))
        evaluated = rank_result.get("all_evaluated", rank_result.get("ranked", []))
        sorted_items = sorted(
            evaluated,
            key=lambda item: Decimal(str(item.get("conviction_score", "0"))),
            reverse=True,
        )
        records: list[CandidateDiagnosticRecord] = []
        for index, item in enumerate(sorted_items, start=1):
            market = item["market"]
            final = Decimal(str(item["conviction_score"]))
            gap = required - final
            blocked = bool(item.get("blocked"))
            if blocked:
                action = "blocked"
            elif final >= required:
                action = "considered_entry"
            else:
                action = "below_threshold"
            pos, neg = _factor_breakdown(item.get("components", {}))
            blocking = _blocking_reasons(item, rank_result, blocked=blocked)
            hist = _candidate_event_fields(item)
            records.append(
                CandidateDiagnosticRecord(
                    decision_id=decision_id,
                    market=market,
                    final_score=final,
                    required_score=required,
                    score_gap=gap,
                    rank=index,
                    action=action,
                    top_positive_factors=pos,
                    top_negative_factors=neg,
                    blocking_reasons=blocking,
                    explanation=item.get("explanation", ""),
                    historical_confidence=hist.get("historical_confidence"),
                    event_support_score=hist.get("event_support_score"),
                    event_sample_count=hist.get("event_sample_count"),
                )
            )
        return records

    def candidate_diagnostics_preview(self, rank_result: dict) -> list[dict]:
        required = Decimal(str(self._settings.alpha_min_conviction_score))
        return [
            c.to_dict()
            for c in self.build_candidate_diagnostics(
                decision_id="preview",
                rank_result=rank_result,
                required_score=required,
            )
        ]

    async def get_latest(self) -> DecisionAnalytics | None:
        return await self._session.scalar(
            select(DecisionAnalytics).order_by(DecisionAnalytics.created_utc.desc()).limit(1)
        )

    async def get_by_decision_id(self, decision_id: str) -> DecisionAnalytics | None:
        return await self._session.scalar(
            select(DecisionAnalytics).where(DecisionAnalytics.decision_id == decision_id)
        )

    async def get_candidates_for_decision(
        self, decision_id: str
    ) -> list[DecisionCandidateDiagnostic]:
        rows = await self._session.execute(
            select(DecisionCandidateDiagnostic)
            .where(DecisionCandidateDiagnostic.decision_id == decision_id)
            .order_by(DecisionCandidateDiagnostic.rank.asc())
        )
        return list(rows.scalars())

    async def get_latest_candidates(self, *, limit: int = 50) -> list[DecisionCandidateDiagnostic]:
        latest = await self.get_latest()
        if latest is None:
            return []
        candidates = await self.get_candidates_for_decision(latest.decision_id)
        return candidates[:limit]

    async def build_summary(self) -> dict:
        limit = self._settings.decision_analytics_summary_limit
        rows = list(
            (
                await self._session.execute(
                    select(DecisionAnalytics)
                    .order_by(DecisionAnalytics.created_utc.desc())
                    .limit(limit)
                )
            ).scalars()
        )
        if not rows:
            return {
                "total_decisions": 0,
                "executed_count": 0,
                "idle_count": 0,
                "rejected_count": 0,
                "average_top_score": None,
                "average_score_gap": None,
                "closest_missed_candidate": None,
                "most_common_idle_reason": None,
                "most_common_blocking_reason": None,
                "markets_most_often_close_to_threshold": [],
                "recommendation": "collect_more_data",
                "explanation": "No decision analytics recorded yet.",
            }

        idle_reasons = Counter(r.reason for r in rows if r.status == "idle")
        blocking_reasons = Counter()
        near_miss_markets: Counter[str] = Counter()
        gaps: list[Decimal] = []
        top_scores: list[Decimal] = []
        closest_miss: dict | None = None
        near_pct = Decimal(str(self._settings.decision_analytics_near_miss_pct))

        for row in rows:
            if row.top_candidate_score is not None:
                top_scores.append(row.top_candidate_score)
            if row.score_gap is not None and row.score_gap > 0:
                gaps.append(row.score_gap)
                if row.required_score and row.required_score > 0:
                    margin = row.score_gap / row.required_score
                    if margin <= near_pct and row.top_candidate_market:
                        near_miss_markets[row.top_candidate_market] += 1
                if closest_miss is None or row.score_gap < closest_miss["_gap"]:
                    closest_miss = {
                        "decision_id": row.decision_id,
                        "market": row.top_candidate_market,
                        "score": str(row.top_candidate_score),
                        "required_score": str(row.required_score),
                        "score_gap": str(row.score_gap),
                        "reason": row.reason,
                        "_gap": row.score_gap,
                    }

        candidate_rows = list(
            (
                await self._session.execute(
                    select(DecisionCandidateDiagnostic).order_by(
                        DecisionCandidateDiagnostic.created_utc.desc()
                    ).limit(limit * 5)
                )
            ).scalars()
        )
        for cand in candidate_rows:
            for reason in cand.blocking_reasons:
                blocking_reasons[reason] += 1

        recommendation = self._recommend(
            total=len(rows),
            idle_reasons=idle_reasons,
            blocking_reasons=blocking_reasons,
            avg_gap=_average(gaps),
            avg_top=_average(top_scores),
            near_miss_count=sum(near_miss_markets.values()),
        )
        if closest_miss is not None:
            closest_miss = {k: v for k, v in closest_miss.items() if k != "_gap"}

        return sanitize_mapping(
            {
                "total_decisions": len(rows),
                "executed_count": sum(1 for r in rows if r.status == "executed"),
                "idle_count": sum(1 for r in rows if r.status == "idle"),
                "rejected_count": sum(1 for r in rows if r.status == "rejected"),
                "average_top_score": str(_average(top_scores)) if top_scores else None,
                "average_score_gap": str(_average(gaps)) if gaps else None,
                "closest_missed_candidate": closest_miss,
                "most_common_idle_reason": idle_reasons.most_common(1)[0][0]
                if idle_reasons
                else None,
                "most_common_blocking_reason": blocking_reasons.most_common(1)[0][0]
                if blocking_reasons
                else None,
                "markets_most_often_close_to_threshold": [
                    market for market, _ in near_miss_markets.most_common(5)
                ],
                "recommendation": recommendation,
                "explanation": _summary_explanation(recommendation, idle_reasons, rows),
            }
        )

    @staticmethod
    def analytics_to_dict(row: DecisionAnalytics) -> dict:
        return sanitize_mapping(
            {
                "decision_id": row.decision_id,
                "correlation_id": row.correlation_id,
                "status": row.status,
                "reason": row.reason,
                "top_candidate_market": row.top_candidate_market,
                "top_candidate_score": (
                    str(row.top_candidate_score) if row.top_candidate_score is not None else None
                ),
                "required_score": (
                    str(row.required_score) if row.required_score is not None else None
                ),
                "score_gap": str(row.score_gap) if row.score_gap is not None else None,
                "rejected_candidates_count": row.rejected_candidates_count,
                "blocked_candidates_count": row.blocked_candidates_count,
                "data_quality_summary": row.data_quality_summary,
                "macro_summary": row.macro_summary,
                "regime_summary": row.regime_summary,
                "risk_summary": row.risk_summary,
                "allocation_summary": row.allocation_summary,
                "historical_confidence": (
                    str(row.historical_confidence)
                    if row.historical_confidence is not None
                    else None
                ),
                "event_support_score": (
                    str(row.event_support_score)
                    if row.event_support_score is not None
                    else None
                ),
                "event_sample_count": row.event_sample_count,
                "explanation": row.explanation,
                "created_utc": row.created_utc.isoformat(),
            }
        )

    @staticmethod
    def candidate_to_dict(row: DecisionCandidateDiagnostic) -> dict:
        return sanitize_mapping(
            {
                "decision_id": row.decision_id,
                "market": row.market,
                "final_score": str(row.final_score),
                "required_score": str(row.required_score),
                "score_gap": str(row.score_gap),
                "rank": row.rank,
                "action": row.action,
                "top_positive_factors": row.top_positive_factors,
                "top_negative_factors": row.top_negative_factors,
                "blocking_reasons": row.blocking_reasons,
                "historical_confidence": (
                    str(row.historical_confidence)
                    if row.historical_confidence is not None
                    else None
                ),
                "event_support_score": (
                    str(row.event_support_score)
                    if row.event_support_score is not None
                    else None
                ),
                "event_sample_count": row.event_sample_count,
                "explanation": row.explanation,
                "created_utc": row.created_utc.isoformat(),
            }
        )

    def _closest_candidate(
        self, candidates: list[CandidateDiagnosticRecord]
    ) -> CandidateDiagnosticRecord | None:
        below = [c for c in candidates if c.score_gap > 0]
        if not below:
            return candidates[0] if candidates else None
        return min(below, key=lambda c: c.score_gap)

    def _build_explanation(
        self,
        *,
        status: str,
        reason: str,
        required: Decimal,
        top: CandidateDiagnosticRecord | None,
        rank_result: dict | None,
        guard_result: PaperRunGuardResult | None,
        selection: GrowthSignalSelection | None,
        candidates: list[CandidateDiagnosticRecord],
    ) -> str:
        if guard_result is not None and not guard_result.can_proceed:
            return (
                f"Decision {status}: blocked before ranking ({reason}). "
                f"{guard_result.explanation}"
            )
        if not candidates:
            if rank_result:
                diagnosis = rank_result.get("no_opportunity_diagnosis", {})
                return diagnosis.get(
                    "explanation",
                    f"No ranked candidates; idle reason {reason}.",
                )
            return f"Decision {status}: {reason}. No candidate diagnostics available."

        if reason == "below_min_conviction_after_ranking" and top is not None:
            margin = _margin_label(
                top.score_gap,
                required,
                near_miss_pct=Decimal(str(self._settings.decision_analytics_near_miss_pct)),
            )
            missing = ", ".join(top.top_negative_factors.keys()) or "see components"
            return (
                f"Idle: closest candidate {top.market} scored {top.final_score:.1f} "
                f"vs required {required:.1f} (gap {top.score_gap:.1f}, {margin}). "
                f"Weakest factors: {missing}. "
                f"{len(candidates)} market(s) evaluated."
            )

        if selection is not None and selection.candidate is None:
            return selection.explanation

        if top is not None:
            return (
                f"Decision {status} ({reason}). Top candidate {top.market} "
                f"conviction {top.final_score:.1f}, required {required:.1f}, "
                f"gap {top.score_gap:.1f}."
            )
        return f"Decision {status}: {reason}."

    def _data_quality_summary(
        self,
        rank_result: dict | None,
        guard_result: PaperRunGuardResult | None,
    ) -> dict:
        if rank_result and "data_quality" in rank_result:
            return sanitize_mapping(rank_result["data_quality"])
        if guard_result is not None:
            return sanitize_mapping(
                {
                    "global_ok": guard_result.decision_context.get("data_quality_global_ok"),
                    "blocking_markets": guard_result.blocking_markets,
                    "warning_markets": guard_result.warning_markets,
                    "tradable_markets": guard_result.tradable_markets,
                }
            )
        return {}

    def _macro_summary(
        self,
        rank_result: dict | None,
        guard_result: PaperRunGuardResult | None,
    ) -> dict:
        if rank_result:
            intel = rank_result.get("risk_intelligence", {})
            macro = intel.get("macro", {})
            if macro:
                return sanitize_mapping(macro)
        if guard_result is not None:
            return sanitize_mapping(
                {"macro_risk_off": guard_result.decision_context.get("macro_risk_off")}
            )
        return {}

    def _regime_summary(
        self,
        rank_result: dict | None,
        guard_result: PaperRunGuardResult | None,
    ) -> dict:
        if rank_result:
            intel = rank_result.get("risk_intelligence", {})
            regime = intel.get("regime", {})
            if regime:
                return sanitize_mapping(regime)
        if guard_result is not None:
            return sanitize_mapping(
                {"regime": guard_result.decision_context.get("regime")}
            )
        return {}

    def _risk_summary(
        self,
        rank_result: dict | None,
        guard_result: PaperRunGuardResult | None,
    ) -> dict:
        if rank_result:
            intel = rank_result.get("risk_intelligence", {})
            if intel:
                return sanitize_mapping(
                    {
                        "trading_gate": intel.get("trading_gate"),
                        "drawdown": intel.get("drawdown"),
                        "risk_profile": intel.get("risk_profile"),
                    }
                )
        if guard_result is not None:
            return sanitize_mapping(
                {
                    "risk_tier": guard_result.decision_context.get("risk_tier"),
                    "drawdown_pct": guard_result.decision_context.get("drawdown_pct"),
                    "block_new_entries": guard_result.decision_context.get(
                        "block_new_entries"
                    ),
                }
            )
        return {}

    def _allocation_summary(
        self,
        rank_result: dict | None,
        selection: GrowthSignalSelection | None,
    ) -> dict:
        summary: dict = {}
        if rank_result:
            summary["trade_frequency"] = rank_result.get("trade_frequency", {})
            summary["generation_metrics"] = rank_result.get("generation_metrics", {})
        if selection is not None:
            summary["actionable_count"] = selection.actionable_count
            summary["idle_allowed"] = selection.idle_allowed
        return sanitize_mapping(summary)

    def _recommend(
        self,
        *,
        total: int,
        idle_reasons: Counter,
        blocking_reasons: Counter,
        avg_gap: Decimal | None,
        avg_top: Decimal | None,
        near_miss_count: int,
    ) -> str:
        if total < 20:
            return "collect_more_data"
        idle_top = idle_reasons.most_common(1)[0][0] if idle_reasons else ""
        if "data_quality" in idle_top or "too_many_market_failures" in idle_top:
            return "data_quality_issue"
        if blocking_reasons and blocking_reasons.most_common(1)[0][0].startswith(
            ("rug_risk", "trading_gate", "risk")
        ):
            return "risk_blocks_dominating"
        if idle_top == "below_min_conviction_after_ranking" and near_miss_count >= 3:
            return "threshold_may_be_too_strict"
        if avg_top is not None and avg_top < Decimal("50"):
            return "alpha_engine_may_be_weak"
        if near_miss_count == 0 and idle_reasons:
            return "healthy_waiting_behavior"
        return "healthy_waiting_behavior"


def _event_evidence_summary(
    rank_result: dict | None,
    top: CandidateDiagnosticRecord | None,
) -> dict:
    if rank_result:
        summary = rank_result.get("event_intelligence") or {}
        if summary:
            return {
                "historical_confidence": _parse_decimal(summary.get("historical_confidence")),
                "event_support_score": _parse_decimal(summary.get("event_support_score")),
                "event_sample_count": summary.get("samples"),
            }
    if top is not None:
        return {
            "historical_confidence": top.historical_confidence,
            "event_support_score": top.event_support_score,
            "event_sample_count": top.event_sample_count,
        }
    return {}


def _candidate_event_fields(item: dict) -> dict:
    intel = item.get("event_intelligence") or {}
    components = item.get("components") or {}
    return {
        "historical_confidence": _parse_decimal(
            intel.get("historical_confidence") or components.get("historical_confidence")
        ),
        "event_support_score": _parse_decimal(
            intel.get("event_support_score") or components.get("event_support_score")
        ),
        "event_sample_count": intel.get("samples"),
    }


def _parse_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _factor_breakdown(components: dict) -> tuple[dict, dict]:
    numeric: list[tuple[str, float]] = []
    for key, value in components.items():
        if key in {"narrative_id", "tier"}:
            continue
        try:
            numeric.append((key, float(value)))
        except (TypeError, ValueError):
            continue
    numeric.sort(key=lambda item: item[1], reverse=True)
    positive = {k: str(v) for k, v in numeric[:3]}
    negative = {k: str(v) for k, v in sorted(numeric, key=lambda item: item[1])[:3]}
    return positive, negative


def _blocking_reasons(item: dict, rank_result: dict, *, blocked: bool) -> list[str]:
    reasons: list[str] = []
    if blocked:
        reasons.append("blocked")
        components = item.get("components", {})
        rug = components.get("risk_score")
        if rug and float(rug) >= 70:
            reasons.append("rug_risk")
    funnel = rank_result.get("generation_metrics", {}).get("exclusion_details", {})
    market = item["market"]
    for reason, markets in funnel.items():
        if market in markets:
            reasons.append(reason)
    return reasons


def _margin_label(gap: Decimal, required: Decimal, *, near_miss_pct: Decimal) -> str:
    if required <= 0:
        return "unknown margin"
    ratio = gap / required
    near_pct = near_miss_pct
    if ratio <= near_pct:
        return "small margin (near miss)"
    if ratio <= Decimal("0.25"):
        return "moderate margin"
    return "large margin"


def _average(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _summary_explanation(
    recommendation: str,
    idle_reasons: Counter,
    rows: list[DecisionAnalytics],
) -> str:
    idle_top = idle_reasons.most_common(1)[0][0] if idle_reasons else "none"
    return (
        f"Analyzed {len(rows)} recent decision(s). "
        f"Most common idle reason: {idle_top}. "
        f"Recommendation: {recommendation}."
    )

"""Structured per-rule data quality evaluation."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.config import Settings
from app.data_quality_adaptive import AdaptiveQualityThresholds
from app.market_volume import volume_24h_eur
from app.models import HistoricalCandle, MarketSnapshot


@dataclass(frozen=True)
class RuleEvaluation:
    rule: str
    passed: bool
    severity: str
    observed: str | None
    threshold: str | None
    explanation: str


@dataclass(frozen=True)
class MarketRuleReport:
    market: str
    tradable: bool
    severity: str
    failed_rules: tuple[RuleEvaluation, ...]
    passed_rules: tuple[RuleEvaluation, ...]
    all_rules: tuple[RuleEvaluation, ...]


def _candle_is_fresh(
    candle: HistoricalCandle,
    settings: Settings,
    *,
    now: datetime,
) -> bool:
    age = (now - candle.candle_start_utc).total_seconds()
    return age <= settings.market_data_stale_seconds


def _candle_ticker_conflict(
    snapshot: MarketSnapshot,
    candle: HistoricalCandle,
) -> str | None:
    if candle.close <= 0 or snapshot.last <= 0:
        return None
    diff = abs(candle.close - snapshot.last) / snapshot.last
    if diff > Decimal("0.05"):
        return f"candle_close={candle.close} vs ticker_last={snapshot.last} ({diff:.1%} diff)"
    return None


def evaluate_market_rules(
    snapshot: MarketSnapshot,
    settings: Settings,
    *,
    thresholds: AdaptiveQualityThresholds | None = None,
    latest_candle: HistoricalCandle | None = None,
    now: datetime | None = None,
) -> MarketRuleReport:
    now = now or datetime.now(UTC)
    market = snapshot.market
    rules: list[RuleEvaluation] = []

    max_stale = settings.market_data_stale_seconds
    age_seconds = (now - snapshot.fetched_utc).total_seconds()
    rules.append(
        RuleEvaluation(
            rule="stale_market_data",
            passed=age_seconds <= max_stale,
            severity="block" if age_seconds > max_stale else "ok",
            observed=str(int(age_seconds)),
            threshold=str(int(max_stale)),
            explanation=(
                "Snapshot age within limit."
                if age_seconds <= max_stale
                else "Snapshot age exceeds stale threshold."
            ),
        )
    )

    prices_ok = snapshot.bid > 0 and snapshot.ask > 0 and snapshot.last > 0
    rules.append(
        RuleEvaluation(
            rule="positive_prices",
            passed=prices_ok,
            severity="block" if not prices_ok else "ok",
            observed=f"bid={snapshot.bid},ask={snapshot.ask},last={snapshot.last}",
            threshold=">0",
            explanation="All prices must be positive.",
        )
    )

    bid_ask_ok = snapshot.ask >= snapshot.bid
    rules.append(
        RuleEvaluation(
            rule="ask_above_bid",
            passed=bid_ask_ok,
            severity="block" if not bid_ask_ok else "ok",
            observed=f"bid={snapshot.bid},ask={snapshot.ask}",
            threshold="ask>=bid",
            explanation="Ask must not be below bid.",
        )
    )

    max_spread = (
        thresholds.max_spread_bps
        if thresholds is not None
        else Decimal(str(settings.max_spread_bps))
    )
    spread = Decimal(snapshot.spread_bps)
    rules.append(
        RuleEvaluation(
            rule="spread_bps",
            passed=spread <= max_spread,
            severity="block" if spread > max_spread else "ok",
            observed=str(spread.quantize(Decimal("0.01"))),
            threshold=str(max_spread.quantize(Decimal("0.01"))),
            explanation=(
                "Spread within threshold."
                if spread <= max_spread
                else "Spread exceeds threshold."
            ),
        )
    )

    vol_eur = volume_24h_eur(snapshot)
    min_volume = (
        thresholds.min_volume_24h_eur
        if thresholds is not None
        else Decimal(str(settings.data_quality_min_volume_24h_eur))
    )
    if vol_eur is None:
        rules.append(
            RuleEvaluation(
                rule="volume_24h_eur",
                passed=False,
                severity="warning",
                observed=None,
                threshold=str(min_volume.quantize(Decimal("0.01"))),
                explanation="Missing 24h volume.",
            )
        )
    else:
        vol_ok = vol_eur >= min_volume
        volume_severity = (
            "block" if settings.data_quality_abnormal_volume_blocks else "warning"
        )
        rules.append(
            RuleEvaluation(
                rule="volume_24h_eur",
                passed=vol_ok,
                severity="ok" if vol_ok else volume_severity,
                observed=str(vol_eur.quantize(Decimal("0.01"))),
                threshold=str(min_volume.quantize(Decimal("0.01"))),
                explanation=(
                    "Volume within threshold."
                    if vol_ok
                    else "Volume below minimum threshold."
                ),
            )
        )

    if latest_candle is not None:
        fresh = _candle_is_fresh(latest_candle, settings, now=now)
        if not fresh:
            rules.append(
                RuleEvaluation(
                    rule="ticker_candle_conflict",
                    passed=True,
                    severity="ok",
                    observed=str(int((now - latest_candle.candle_start_utc).total_seconds())),
                    threshold=str(int(max_stale)),
                    explanation="Candle too stale for ticker comparison; check skipped.",
                )
            )
        else:
            conflict = _candle_ticker_conflict(snapshot, latest_candle)
            rules.append(
                RuleEvaluation(
                    rule="ticker_candle_conflict",
                    passed=conflict is None,
                    severity="block" if conflict else "ok",
                    observed=conflict or "no_conflict",
                    threshold="<=5% price diff",
                    explanation=(
                        "Ticker and fresh candle agree."
                        if conflict is None
                        else "Ticker and candle price diverge."
                    ),
                )
            )

    failed = tuple(r for r in rules if not r.passed and r.severity == "block")
    warnings = tuple(r for r in rules if not r.passed and r.severity == "warning")

    if failed:
        severity = "block"
    elif warnings:
        severity = "warning"
    else:
        severity = "ok"

    # Escalate volume warning to block when combined with hard failures.
    if failed and any(r.rule == "volume_24h_eur" for r in warnings):
        volume_warnings = [r for r in warnings if r.rule == "volume_24h_eur"]
        if not any(r.rule == "volume_24h_eur" for r in failed):
            failed = failed + tuple(
                RuleEvaluation(
                    rule=r.rule,
                    passed=False,
                    severity="block",
                    observed=r.observed,
                    threshold=r.threshold,
                    explanation=r.explanation + " Escalated due to other blockers.",
                )
                for r in volume_warnings
            )
        severity = "block"

    tradable = severity != "block"
    passed_rules = tuple(r for r in rules if r.passed)

    return MarketRuleReport(
        market=market,
        tradable=tradable,
        severity=severity,
        failed_rules=failed,
        passed_rules=passed_rules,
        all_rules=tuple(rules),
    )


def missing_snapshot_report(market: str) -> MarketRuleReport:
    rule = RuleEvaluation(
        rule="missing_market_data",
        passed=False,
        severity="block",
        observed=None,
        threshold="snapshot_required",
        explanation="No market snapshot available; run market harvest.",
    )
    return MarketRuleReport(
        market=market,
        tradable=False,
        severity="block",
        failed_rules=(rule,),
        passed_rules=(),
        all_rules=(rule,),
    )


def rule_to_dict(rule: RuleEvaluation) -> dict:
    return {
        "rule": rule.rule,
        "passed": rule.passed,
        "severity": rule.severity,
        "observed": rule.observed,
        "threshold": rule.threshold,
        "explanation": rule.explanation,
        "failed_rule": rule.rule if not rule.passed else None,
    }


def market_report_to_dict(report: MarketRuleReport) -> dict:
    primary_fail = report.failed_rules[0] if report.failed_rules else None
    return {
        "market": report.market,
        "tradable": report.tradable,
        "severity": report.severity,
        "failed_rule": primary_fail.rule if primary_fail else None,
        "observed": primary_fail.observed if primary_fail else None,
        "threshold": primary_fail.threshold if primary_fail else None,
        "explanation": primary_fail.explanation if primary_fail else "All rules passed.",
        "failed_rules": [rule_to_dict(r) for r in report.failed_rules],
        "rules": [rule_to_dict(r) for r in report.all_rules],
    }

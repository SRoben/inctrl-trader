from dataclasses import dataclass
from datetime import UTC, datetime

from app.asset_universe import build_asset_universe
from app.config import Settings
from app.data_quality_adaptive import AdaptiveQualityThresholds, build_threshold_map
from app.data_quality_rules import (
    evaluate_market_rules,
    missing_snapshot_report,
    rule_to_dict,
)
from app.models import HistoricalCandle, MarketSnapshot

ETH_BENCHMARK_MARKET = "ETH-EUR"

# Legacy reason aliases for callers expecting older names.
_RULE_ALIASES: dict[str, str] = {
    "spread_bps": "high_spread",
    "volume_24h_eur": "abnormal_volume",
    "positive_prices": "bad_price",
    "ask_above_bid": "bad_price",
}


def _legacy_reason(rule: str) -> str:
    return _RULE_ALIASES.get(rule, rule)


@dataclass(frozen=True)
class DataQualityResult:
    ok: bool
    severity: str
    reason: str
    reasons: tuple[str, ...]
    market: str | None = None
    details: dict[str, str] | None = None


@dataclass(frozen=True)
class MarketQualityStatus:
    market: str
    tradable: bool
    severity: str
    reasons: tuple[str, ...]
    details: dict[str, str]
    thresholds: dict[str, str] | None = None
    failed_rule: str | None = None
    observed: str | None = None
    threshold: str | None = None
    explanation: str | None = None
    rule_diagnostics: tuple[dict, ...] = ()


@dataclass(frozen=True)
class DataQualityAssessment:
    global_ok: bool
    global_block_reason: str | None
    per_market_status: tuple[MarketQualityStatus, ...]
    blocking_markets: tuple[str, ...]
    warning_markets: tuple[str, ...]
    tradable_markets: tuple[str, ...]
    adaptive_thresholds: tuple[dict, ...]
    explanation: str
    observed_utc: datetime
    checked_markets: int = 0
    failure_ratio: float = 0.0

    @property
    def ok(self) -> bool:
        return self.global_ok


@dataclass(frozen=True)
class DataQualityStatus:
    global_ok: bool
    per_market_status: tuple[MarketQualityStatus, ...]
    blocking_markets: tuple[str, ...]
    warning_markets: tuple[str, ...]
    global_block_reason: str | None
    adaptive_thresholds: tuple[dict, ...]
    explanation: str
    observed_utc: datetime
    checked_markets: int
    failure_ratio: float = 0.0

    @property
    def ok(self) -> bool:
        return self.global_ok

    @property
    def reason(self) -> str:
        return self.global_block_reason or "ok"


def _status_from_rule_report(
    report,
    *,
    threshold_details: dict[str, str],
) -> MarketQualityStatus:
    primary = report.failed_rules[0] if report.failed_rules else None
    warning_rules = tuple(
        r for r in report.all_rules if not r.passed and r.severity == "warning"
    )
    reasons: tuple[str, ...]
    if report.tradable and not warning_rules:
        reasons = ("ok",)
    else:
        failed = tuple(dict.fromkeys(_legacy_reason(r.rule) for r in report.failed_rules))
        warned = tuple(
            dict.fromkeys(
                _legacy_reason(r.rule)
                for r in report.all_rules
                if not r.passed and r.severity == "warning"
            )
        )
        reasons = failed + warned

    details = dict(threshold_details)
    if primary:
        details.update(
            {
                "failed_rule": primary.rule,
                "observed": primary.observed or "",
                "threshold": primary.threshold or "",
                "explanation": primary.explanation,
            }
        )

    return MarketQualityStatus(
        market=report.market,
        tradable=report.tradable,
        severity=report.severity,
        reasons=reasons,
        details=details,
        thresholds=threshold_details or None,
        failed_rule=primary.rule if primary else None,
        observed=primary.observed if primary else None,
        threshold=primary.threshold if primary else None,
        explanation=primary.explanation if primary else "All rules passed.",
        rule_diagnostics=tuple(rule_to_dict(r) for r in report.all_rules),
    )


def _checked_markets(settings: Settings, whitelist_markets: list[str] | None) -> list[str]:
    if whitelist_markets is not None:
        return whitelist_markets
    return list(build_asset_universe(settings).markets)


def analyze_data_quality(
    snapshots: dict[str, MarketSnapshot],
    settings: Settings,
    *,
    whitelist_markets: list[str] | None = None,
    now: datetime | None = None,
    candle_map: dict[str, HistoricalCandle] | None = None,
) -> DataQualityAssessment:
    now = now or datetime.now(UTC)
    candle_map = candle_map or {}
    whitelist = _checked_markets(settings, whitelist_markets)

    if not whitelist:
        return DataQualityAssessment(
            global_ok=False,
            global_block_reason="missing_market_data",
            per_market_status=(),
            blocking_markets=(),
            warning_markets=(),
            tradable_markets=(),
            adaptive_thresholds=(),
            explanation="No tradable universe markets configured; global trading blocked.",
            observed_utc=now,
            checked_markets=0,
            failure_ratio=1.0,
        )

    per_market: list[MarketQualityStatus] = []
    blocking: list[str] = []
    warning: list[str] = []
    tradable: list[str] = []
    threshold_map = build_threshold_map(settings, snapshots, whitelist=whitelist)

    for market in whitelist:
        snapshot = snapshots.get(market)
        adaptive = threshold_map.get(market)
        threshold_details = (
            {
                "min_volume_24h_eur": str(adaptive.min_volume_24h_eur),
                "max_spread_bps": str(adaptive.max_spread_bps),
                "tier": str(adaptive.tier),
            }
            if adaptive
            else {}
        )
        if snapshot is None:
            report = missing_snapshot_report(market)
            status = _status_from_rule_report(
                report,
                threshold_details=threshold_details,
            )
            per_market.append(status)
            blocking.append(market)
            continue

        report = evaluate_market_rules(
            snapshot,
            settings,
            thresholds=adaptive,
            latest_candle=candle_map.get(market),
            now=now,
        )
        status = _status_from_rule_report(
            report,
            threshold_details=threshold_details,
        )
        per_market.append(status)
        if status.severity == "block":
            blocking.append(market)
        elif status.severity == "warning":
            warning.append(market)
        if status.tradable:
            tradable.append(market)

    failure_ratio = len(blocking) / len(whitelist)
    threshold = settings.data_quality_global_failure_threshold_percent
    global_block_reason: str | None = None

    markets_with_snapshots = sum(1 for market in whitelist if market in snapshots)
    if markets_with_snapshots == 0:
        global_block_reason = "missing_market_data"
    elif failure_ratio >= threshold:
        global_block_reason = "too_many_market_failures"
    else:
        if settings.data_quality_require_btc_for_global_regime:
            btc = settings.alpha_benchmark_market
            btc_status = next((s for s in per_market if s.market == btc), None)
            if btc_status is None or btc_status.severity == "block":
                global_block_reason = "benchmark_btc_invalid"
        if global_block_reason is None and settings.data_quality_require_eth_for_global_regime:
            eth_status = next((s for s in per_market if s.market == ETH_BENCHMARK_MARKET), None)
            if eth_status is None or eth_status.severity == "block":
                global_block_reason = "benchmark_eth_invalid"

    global_ok = global_block_reason is None
    explanation = _build_explanation(
        global_ok=global_ok,
        global_block_reason=global_block_reason,
        blocking=blocking,
        warning=warning,
        tradable=tradable,
        whitelist_count=len(whitelist),
        failure_ratio=failure_ratio,
        settings=settings,
    )

    return DataQualityAssessment(
        global_ok=global_ok,
        global_block_reason=global_block_reason,
        per_market_status=tuple(per_market),
        blocking_markets=tuple(blocking),
        warning_markets=tuple(warning),
        tradable_markets=tuple(tradable),
        adaptive_thresholds=tuple(
            {
                "market": market,
                "min_volume_24h_eur": str(threshold_map[market].min_volume_24h_eur),
                "max_spread_bps": str(threshold_map[market].max_spread_bps),
                "tier": threshold_map[market].tier,
                "explanation": threshold_map[market].explanation,
            }
            for market in whitelist
            if market in threshold_map
        ),
        explanation=explanation,
        observed_utc=now,
        checked_markets=len(whitelist),
        failure_ratio=failure_ratio,
    )


def _build_explanation(
    *,
    global_ok: bool,
    global_block_reason: str | None,
    blocking: list[str],
    warning: list[str],
    tradable: list[str],
    whitelist_count: int,
    failure_ratio: float,
    settings: Settings,
) -> str:
    threshold = settings.data_quality_global_failure_threshold_percent
    if not global_ok:
        return (
            f"Global data quality block: {global_block_reason}. "
            f"{len(blocking)}/{whitelist_count} markets blocked "
            f"({failure_ratio:.0%} failure ratio; global threshold {threshold:.0%})."
        )
    parts = [f"Global data quality OK; {len(tradable)} tradable market(s)."]
    if blocking:
        parts.append(f"Blocked: {', '.join(blocking)}.")
    if warning:
        parts.append(f"Warnings: {', '.join(warning)}.")
    parts.append(
        f"Global block triggers at or above {threshold:.0%} universe failure ratio "
        f"or invalid required benchmarks."
    )
    return " ".join(parts)


def validate_snapshot(
    snapshot: MarketSnapshot,
    settings: Settings,
    *,
    now: datetime | None = None,
    latest_candle: HistoricalCandle | None = None,
    thresholds: AdaptiveQualityThresholds | None = None,
) -> DataQualityResult:
    now = now or datetime.now(UTC)
    report = evaluate_market_rules(
        snapshot,
        settings,
        thresholds=thresholds,
        latest_candle=latest_candle,
        now=now,
    )
    status = _status_from_rule_report(report, threshold_details={})
    reason = status.reasons[0] if status.reasons and status.reasons[0] != "ok" else "ok"
    return DataQualityResult(
        ok=status.tradable,
        severity=status.severity,
        reason=reason,
        reasons=status.reasons,
        market=snapshot.market,
        details=status.details or None,
    )


def validate_market_snapshots(
    snapshots: dict[str, MarketSnapshot],
    settings: Settings,
    *,
    now: datetime | None = None,
    candle_map: dict[str, HistoricalCandle] | None = None,
) -> DataQualityResult:
    assessment = analyze_data_quality(
        snapshots,
        settings,
        now=now,
        candle_map=candle_map,
    )
    if not assessment.global_ok:
        return DataQualityResult(
            ok=False,
            severity="block",
            reason=assessment.global_block_reason or "data_quality_global_block",
            reasons=(assessment.global_block_reason or "data_quality_global_block",),
            market=assessment.blocking_markets[0] if assessment.blocking_markets else None,
            details={"blocking_markets": ",".join(assessment.blocking_markets)},
        )
    return DataQualityResult(
        ok=True,
        severity="ok" if not assessment.warning_markets else "warning",
        reason="ok",
        reasons=("ok",),
        details={
            "tradable_markets": ",".join(assessment.tradable_markets),
            "blocking_markets": ",".join(assessment.blocking_markets),
            "warning_markets": ",".join(assessment.warning_markets),
        },
    )


class DataQualityService:
    """Validate market data quality with per-market and global gates."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def analyze(
        self,
        snapshots: dict[str, MarketSnapshot],
        *,
        whitelist_markets: list[str] | None = None,
        now: datetime | None = None,
        candle_map: dict[str, HistoricalCandle] | None = None,
    ) -> DataQualityAssessment:
        return analyze_data_quality(
            snapshots,
            self._settings,
            whitelist_markets=whitelist_markets,
            now=now,
            candle_map=candle_map,
        )

    def validate_snapshots(
        self,
        snapshots: dict[str, MarketSnapshot],
        *,
        now: datetime | None = None,
        candle_map: dict[str, HistoricalCandle] | None = None,
    ) -> DataQualityResult:
        return validate_market_snapshots(
            snapshots,
            self._settings,
            now=now,
            candle_map=candle_map,
        )

    def build_status(
        self,
        snapshots: dict[str, MarketSnapshot],
        *,
        candle_map: dict[str, HistoricalCandle] | None = None,
    ) -> DataQualityStatus:
        assessment = self.analyze(snapshots, candle_map=candle_map)
        return DataQualityStatus(
            global_ok=assessment.global_ok,
            per_market_status=assessment.per_market_status,
            blocking_markets=assessment.blocking_markets,
            warning_markets=assessment.warning_markets,
            global_block_reason=assessment.global_block_reason,
            adaptive_thresholds=assessment.adaptive_thresholds,
            explanation=assessment.explanation,
            observed_utc=assessment.observed_utc,
            checked_markets=assessment.checked_markets,
            failure_ratio=assessment.failure_ratio,
        )

    def build_debug(
        self,
        snapshots: dict[str, MarketSnapshot],
        *,
        candle_map: dict[str, HistoricalCandle] | None = None,
        now: datetime | None = None,
    ) -> dict:
        assessment = self.analyze(snapshots, candle_map=candle_map, now=now)
        markets_debug = []
        for status in assessment.per_market_status:
            markets_debug.append(
                {
                    "market": status.market,
                    "tradable": status.tradable,
                    "severity": status.severity,
                    "failed_rule": status.failed_rule,
                    "observed": status.observed,
                    "threshold": status.threshold,
                    "explanation": status.explanation,
                    "rules": list(status.rule_diagnostics),
                }
            )
        return {
            "global_ok": assessment.global_ok,
            "global_block_reason": assessment.global_block_reason,
            "failure_ratio": assessment.failure_ratio,
            "checked_markets": assessment.checked_markets,
            "tradable_markets": list(assessment.tradable_markets),
            "blocking_markets": list(assessment.blocking_markets),
            "warning_markets": list(assessment.warning_markets),
            "adaptive_thresholds": list(assessment.adaptive_thresholds),
            "markets": markets_debug,
            "explanation": assessment.explanation,
            "observed_utc": assessment.observed_utc.isoformat(),
        }

    def can_trade(
        self,
        snapshots: dict[str, MarketSnapshot],
        *,
        now: datetime | None = None,
        candle_map: dict[str, HistoricalCandle] | None = None,
    ) -> bool:
        return self.analyze(snapshots, now=now, candle_map=candle_map).global_ok

    def is_market_tradable(self, market: str, assessment: DataQualityAssessment) -> bool:
        return market in assessment.tradable_markets

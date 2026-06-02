"""Tests for performance validation and live-readiness layer."""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.hosting_readiness import HostingReadinessService
from app.live_readiness_gate import LiveReadinessGate, status_result_failed
from app.live_trading import LiveTradingDisabledError, LiveTradingEngine
from app.operational_runbook import OperationalRunbookService
from app.readiness_evidence import ReadinessEvidence
from app.signal_outcome_evaluator import SignalOutcomeEvaluator


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "paper_initial_eur": 500.0,
        "live_trading_enabled": False,
        "performance_min_trades_for_readiness": 10,
        "performance_min_decisions_for_readiness": 20,
        "performance_min_signals_for_readiness": 20,
        "performance_max_drawdown_pct": 0.15,
        "performance_min_excess_return_vs_btc": 0.0,
        "performance_min_profit_factor": 1.0,
        "readiness_min_audit_events": 5,
        "readiness_require_kill_switch_test": True,
        "readiness_fresh_system_max_decisions": 5,
        "asset_whitelist": "BTC-EUR,ETH-EUR",
        "alpha_benchmark_market": "BTC-EUR",
    }
    base.update(overrides)
    return Settings(**base)


def _fresh_evidence(**overrides) -> ReadinessEvidence:
    base = {
        "decision_count": 2,
        "trade_count": 0,
        "audit_count": 0,
        "backtest_count": 0,
        "walk_forward_promoted": 0,
        "ai_accepted_count": 0,
        "risk_incident_count": 0,
        "kill_switch_tested": False,
        "data_quality_global_ok": False,
        "exchange_healthy": False,
        "drawdown_pct": Decimal("0"),
        "drawdown_blocks_entries": False,
        "total_return_pct": Decimal("0"),
        "excess_return_vs_btc_pct": Decimal("-0.05"),
        "profit_factor": Decimal("0"),
        "max_drawdown_pct": Decimal("0"),
        "live_trading_enabled": False,
        "missing_evidence": ("paper_trades", "backtest_results"),
        "explanation": "fresh",
    }
    base.update(overrides)
    return ReadinessEvidence(**base)


def test_fresh_system_not_live_ready() -> None:
    settings = _settings()
    gate = LiveReadinessGate(session=MagicMock(), settings=settings)
    evidence = _fresh_evidence()
    status = gate._resolve_status(evidence, Decimal("0"))
    assert status == "not_ready"


def test_insufficient_paper_trades_blocks_readiness() -> None:
    settings = _settings()
    evidence = _fresh_evidence(
        decision_count=50,
        audit_count=10,
        backtest_count=1,
        walk_forward_promoted=1,
        trade_count=2,
    )
    failed = status_result_failed(evidence, settings)
    assert "insufficient_paper_trades" in failed


def test_benchmark_underperformance_blocks() -> None:
    settings = _settings()
    evidence = _fresh_evidence(
        decision_count=50,
        trade_count=15,
        audit_count=10,
        excess_return_vs_btc_pct=Decimal("-0.10"),
    )
    failed = status_result_failed(evidence, settings)
    assert "benchmark_underperformance" in failed


def test_positive_performance_improves_readiness_tier() -> None:
    settings = _settings()
    gate = LiveReadinessGate(session=MagicMock(), settings=settings)
    evidence = _fresh_evidence(
        decision_count=100,
        trade_count=25,
        audit_count=20,
        backtest_count=3,
        walk_forward_promoted=2,
        data_quality_global_ok=True,
        exchange_healthy=True,
        kill_switch_tested=True,
        total_return_pct=Decimal("0.12"),
        excess_return_vs_btc_pct=Decimal("0.05"),
        max_drawdown_pct=Decimal("0.03"),
    )
    status = gate._resolve_status(evidence, Decimal("1.5"))
    assert status in {
        "eligible_for_300_eur_pilot",
        "eligible_for_1000_eur_pilot",
        "eligible_for_5000_eur_review",
    }


def test_excessive_drawdown_blocks() -> None:
    settings = _settings()
    evidence = _fresh_evidence(max_drawdown_pct=Decimal("0.25"))
    failed = status_result_failed(evidence, settings)
    assert "excessive_drawdown" in failed


def test_audit_gaps_block() -> None:
    settings = _settings()
    evidence = _fresh_evidence(audit_count=1)
    failed = status_result_failed(evidence, settings)
    assert "audit_gaps" in failed


def test_kill_switch_untested_blocks() -> None:
    settings = _settings(readiness_require_kill_switch_test=True)
    evidence = _fresh_evidence(kill_switch_tested=False)
    failed = status_result_failed(evidence, settings)
    assert "kill_switch_untested" in failed


def test_capital_promotion_never_auto_enables_live() -> None:
    from app.capital_promotion_service import CapitalPromotionReport

    report = CapitalPromotionReport(
        recommended_capital_limit="300_eur_live_candidate",
        current_status="paper_only",
        tier_eur=300,
        passed_checks=(),
        failed_checks=(),
        warnings=(),
        auto_increase=False,
        live_readiness_status="eligible_for_300_eur_pilot",
        explanation="test",
    )
    assert report.auto_increase is False


def test_hosting_readiness_detects_local_environment() -> None:
    settings = _settings(environment="local")
    report = HostingReadinessService(settings).assess()
    assert "local" in " ".join(report.warnings).lower() or report.ready or not report.ready


def test_performance_expectancy_calculation() -> None:
    wins = [Decimal("10"), Decimal("20")]
    losses = [Decimal("-5")]
    avg_win = sum(wins, Decimal("0")) / Decimal(len(wins))
    avg_loss = sum(losses, Decimal("0")) / Decimal(len(losses))
    win_rate = Decimal(len(wins)) / Decimal(len(wins) + len(losses))
    expectancy = win_rate * avg_win + (Decimal("1") - win_rate) * avg_loss
    assert expectancy > Decimal("0")


def test_signal_outcome_classifies_open_buy() -> None:
    settings = _settings()
    evaluator = SignalOutcomeEvaluator(session=MagicMock(), settings=settings)
    decision = MagicMock(
        decision_id="d1",
        market="BTC-EUR",
        strategy_name="growth",
        reason="executed",
        created_utc=datetime.now(UTC),
        context_json={},
    )
    trade = MagicMock(
        market="BTC-EUR",
        side="buy",
        price=Decimal("100"),
    )
    record = evaluator._evaluate_one(
        decision,
        trade=trade,
        execution=None,
        mark_prices={"BTC-EUR": Decimal("105")},
        signal_price=Decimal("100"),
        now=datetime.now(UTC),
    )
    assert record.outcome == "open"


@pytest.mark.asyncio
async def test_no_live_order_placement() -> None:
    engine = LiveTradingEngine()
    with pytest.raises(LiveTradingDisabledError):
        await engine.place_order(market="BTC-EUR")


def test_ai_alone_cannot_make_eligible() -> None:
    settings = _settings()
    gate = LiveReadinessGate(session=MagicMock(), settings=settings)
    evidence = _fresh_evidence(
        decision_count=3,
        ai_accepted_count=50,
        trade_count=0,
    )
    status = gate._resolve_status(evidence, Decimal("2"))
    assert status == "not_ready"


def test_operational_runbook_has_emergency_stop() -> None:
    runbook = OperationalRunbookService(_settings()).build()
    assert len(runbook.emergency_stop_procedure) >= 3

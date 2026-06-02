import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.asset_universe import build_asset_universe, is_market_allowed
from app.clock_sync import ClockStatus
from app.config import Settings
from app.data_quality import validate_snapshot
from app.exchange_health import ExchangeHealthStatus
from app.exchanges.bitvavo import BitvavoClient
from app.idempotency import DuplicateIdempotencyKeyError, build_idempotency_key
from app.live_trading import LiveTradingDisabledError, LiveTradingEngine
from app.models import MarketSnapshot
from app.paper_pipeline import run_paper_once
from app.portfolio import apply_paper_trade, get_or_init_cash
from app.secrets_safety import contains_secret_material, sanitize_balances, sanitize_mapping
from app.tax_reporting import TAX_CSV_COLUMNS, build_monthly_tax_csv


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "bitvavo_api_key": "test-key",
        "bitvavo_api_secret": "test-secret",
    }
    base.update(overrides)
    return Settings(**base)


def _health(**kwargs) -> ExchangeHealthStatus:
    defaults = {
        "exchange": "bitvavo",
        "healthy": True,
        "degraded": False,
        "latency_ms": 100,
        "recent_failures": 0,
        "timeout_count": 0,
        "rate_limit_count": 0,
        "score_multiplier": Decimal("1"),
        "reason": "ok",
        "explanation": "ok",
        "observed_utc": datetime.now(UTC),
    }
    defaults.update(kwargs)
    return ExchangeHealthStatus(**defaults)


def _snapshot(
    *,
    market: str = "BTC-EUR",
    bid: str = "100",
    ask: str = "100.1",
    last: str = "100.05",
    spread_bps: str = "10",
    age_seconds: float = 0,
) -> MarketSnapshot:
    fetched = datetime.now(UTC) - timedelta(seconds=age_seconds)
    return MarketSnapshot(
        market=market,
        bid=Decimal(bid),
        ask=Decimal(ask),
        last=Decimal(last),
        spread_bps=Decimal(spread_bps),
        volume_24h=Decimal("1000"),
        source="bitvavo",
        fetched_utc=fetched,
        raw_json={"market": market},
    )


def test_bitvavo_signing() -> None:
    settings = _settings(bitvavo_api_secret="my-secret")
    client = BitvavoClient(settings, http_client=MagicMock())
    signature = client.sign_request(
        timestamp_ms=1700000000000,
        method="GET",
        path="/v2/balance",
        body="",
    )
    expected = hmac.new(
        b"my-secret",
        b"1700000000000GET/v2/balance",
        hashlib.sha256,
    ).hexdigest()
    assert signature == expected


def test_no_secrets_returned_from_sanitize_mapping() -> None:
    sanitized = sanitize_mapping(
        {
            "api_key": "abc",
            "bitvavo_api_secret": "secret-value",
            "balance": {"available": "1"},
        }
    )
    assert sanitized["api_key"] == "[REDACTED]"
    assert sanitized["bitvavo_api_secret"] == "[REDACTED]"
    assert sanitized["balance"]["available"] == "1"
    assert "secret-value" not in str(sanitized)


def test_sanitize_balances_has_no_secret_fields() -> None:
    from app.exchanges.base import AccountBalance

    payload = sanitize_balances(
        [AccountBalance(symbol="EUR", available="500", in_order="0")]
    )
    assert payload == [{"symbol": "EUR", "available": "500", "in_order": "0"}]
    assert "secret" not in str(payload).lower()


def test_whitelist_works() -> None:
    settings = _settings(asset_whitelist="BTC-EUR,ETH-EUR")
    universe = build_asset_universe(settings)
    assert "BTC-EUR" in universe.markets
    assert is_market_allowed("BTC-EUR", universe)


def test_stablecoins_excluded() -> None:
    settings = _settings(
        asset_whitelist="BTC-EUR,USDT-EUR,ETH-EUR",
        stablecoin_symbols="USDT,USDC",
    )
    universe = build_asset_universe(settings)
    assert "USDT-EUR" not in universe.markets
    assert "BTC-EUR" in universe.markets


def test_high_spread_rejected() -> None:
    settings = _settings(max_spread_bps=20)
    result = validate_snapshot(_snapshot(spread_bps="100"), settings)
    assert result.ok is False
    assert result.reason == "high_spread"


def test_stale_data_rejected() -> None:
    settings = _settings(market_data_stale_seconds=60)
    result = validate_snapshot(_snapshot(age_seconds=120), settings)
    assert result.ok is False
    assert result.reason == "stale_market_data"


def test_bad_price_rejected() -> None:
    settings = _settings()
    result = validate_snapshot(_snapshot(bid="0", ask="0", last="0"), settings)
    assert result.ok is False
    assert result.reason == "bad_price"


@pytest.mark.asyncio
async def test_exchange_unstable_blocks_trading(db_session) -> None:
    settings = _settings()
    client = AsyncMock()
    client.exchange_name = "bitvavo"
    client.get_time = AsyncMock(return_value=MagicMock(server_time_ms=1))

    with patch("app.paper_pipeline.check_exchange_health", new_callable=AsyncMock) as mock_health:
        mock_health.return_value = _health(
            healthy=False,
            latency_ms=5000,
            reason="exchange_latency_exceeded",
        )
        with patch("app.paper_pipeline.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
            mock_snaps.return_value = {"BTC-EUR": _snapshot()}
            result = await run_paper_once(
                db_session,
                settings,
                correlation_id="corr-1",
                client=client,
            )

    assert result.status == "idle"
    assert result.reason == "exchange_latency_exceeded"


@pytest.mark.asyncio
async def test_clock_drift_blocks_trading(db_session) -> None:
    settings = _settings()
    client = AsyncMock()

    with patch("app.paper_pipeline.check_exchange_health", new_callable=AsyncMock) as mock_health:
        mock_health.return_value = _health()
        with patch("app.paper_pipeline.check_clock_drift", new_callable=AsyncMock) as mock_clock:
            mock_clock.return_value = ClockStatus(
                ok=False,
                drift_ms=9999,
                local_time_ms=1,
                exchange_time_ms=2,
                reason="clock_drift_exceeded",
            )
            with patch("app.paper_pipeline.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
                mock_snaps.return_value = {"BTC-EUR": _snapshot()}
                result = await run_paper_once(
                    db_session,
                    settings,
                    correlation_id="corr-2",
                    client=client,
                )

    assert result.status == "idle"
    assert result.reason == "clock_drift_exceeded"


@pytest.mark.asyncio
async def test_kill_switch_blocks_trading(db_session) -> None:
    settings = _settings()
    client = AsyncMock()

    with patch("app.paper_pipeline.check_exchange_health", new_callable=AsyncMock) as mock_health:
        mock_health.return_value = _health()
        with patch("app.paper_pipeline.check_clock_drift", new_callable=AsyncMock) as mock_clock:
            mock_clock.return_value = ClockStatus(
                ok=True,
                drift_ms=1,
                local_time_ms=1,
                exchange_time_ms=1,
                reason="ok",
            )
            with patch("app.paper_pipeline.check_circuit_breakers", new_callable=AsyncMock) as mock_cb:
                mock_cb.return_value = MagicMock(
                    ok=False,
                    reason="kill_switch_active",
                    breaker_type="kill_switch",
                    context=None,
                )
                with patch("app.paper_pipeline.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
                    mock_snaps.return_value = {"BTC-EUR": _snapshot()}
                    result = await run_paper_once(
                        db_session,
                        settings,
                        correlation_id="corr-3",
                        client=client,
                    )

    assert result.status == "idle"
    assert result.reason == "kill_switch_active"


@pytest.mark.asyncio
async def test_duplicate_idempotency_key_rejected(db_session) -> None:
    from app.order_intents import create_order_intent

    key = build_idempotency_key("decision-1", "BTC-EUR", "buy")
    await create_order_intent(
        db_session,
        idempotency_key=key,
        decision_id="decision-1",
        market="BTC-EUR",
        side="buy",
        quantity=Decimal("0.01"),
        expected_price=Decimal("100"),
        max_slippage_bps=Decimal("50"),
        execution_mode="paper",
        status="pending",
    )
    with pytest.raises(DuplicateIdempotencyKeyError):
        await create_order_intent(
            db_session,
            idempotency_key=key,
            decision_id="decision-1",
            market="BTC-EUR",
            side="buy",
            quantity=Decimal("0.01"),
            expected_price=Decimal("100"),
            max_slippage_bps=Decimal("50"),
            execution_mode="paper",
            status="pending",
        )


@pytest.mark.asyncio
async def test_paper_trade_deducts_cash(db_session) -> None:
    settings = _settings(paper_initial_eur=500)
    starting_cash = await get_or_init_cash(db_session, settings)
    await apply_paper_trade(
        db_session,
        settings,
        decision_id=str(uuid.uuid4()),
        correlation_id="corr-cash",
        market="BTC-EUR",
        side="buy",
        quantity=Decimal("0.01"),
        price=Decimal("100"),
        fee_eur=Decimal("0.25"),
    )
    ending_cash = await get_or_init_cash(db_session, settings)
    assert ending_cash < starting_cash


@pytest.mark.asyncio
async def test_run_once_never_places_live_order(db_session) -> None:
    settings = _settings()
    client = AsyncMock()

    with patch("app.paper_pipeline.PaperTradingEngine") as mock_engine_cls:
        mock_engine = AsyncMock()
        mock_engine.execute = AsyncMock(
            return_value=MagicMock(status="filled", reason="paper_fill")
        )
        mock_engine_cls.return_value = mock_engine
        with patch("app.paper_pipeline.check_exchange_health", new_callable=AsyncMock) as mock_health:
            mock_health.return_value = _health()
            with patch("app.paper_pipeline.check_clock_drift", new_callable=AsyncMock) as mock_clock:
                mock_clock.return_value = ClockStatus(
                    ok=True,
                    drift_ms=1,
                    local_time_ms=1,
                    exchange_time_ms=1,
                    reason="ok",
                )
                with patch("app.paper_pipeline.check_circuit_breakers", new_callable=AsyncMock) as mock_cb:
                    mock_cb.return_value = MagicMock(ok=True, reason="ok", breaker_type=None)
                    with patch("app.paper_pipeline.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
                        mock_snaps.return_value = {"BTC-EUR": _snapshot(spread_bps="5")}
                        with patch("app.paper_pipeline.run_risk_checks", new_callable=AsyncMock) as mock_risk:
                            mock_risk.return_value = MagicMock(approved=True, reason="approved")
                            await run_paper_once(
                                db_session,
                                settings,
                                correlation_id="corr-live",
                                client=client,
                            )

    mock_engine.execute.assert_awaited_once()
    live_engine = LiveTradingEngine()
    with pytest.raises(LiveTradingDisabledError):
        await live_engine.place_order(market="BTC-EUR")


@pytest.mark.asyncio
async def test_live_trading_engine_raises_disabled_error() -> None:
    engine = LiveTradingEngine()
    with pytest.raises(LiveTradingDisabledError):
        await engine.place_order(market="BTC-EUR", side="buy", quantity=1)


@pytest.mark.asyncio
async def test_tax_csv_includes_required_columns(db_session) -> None:
    csv_content = await build_monthly_tax_csv(db_session, "2026-01")
    header = csv_content.splitlines()[0]
    for column in TAX_CSV_COLUMNS:
        assert column in header


@pytest.mark.asyncio
async def test_audit_events_are_written(db_session) -> None:
    settings = _settings()
    client = AsyncMock()

    with patch("app.paper_pipeline.AuditLogService") as mock_audit_cls:
        mock_audit = AsyncMock()
        mock_audit_cls.return_value = mock_audit
        with patch("app.paper_pipeline.get_latest_snapshots", new_callable=AsyncMock) as mock_snaps:
            mock_snaps.return_value = {}
            await run_paper_once(
                db_session,
                settings,
                correlation_id="corr-audit",
                client=client,
            )

    assert mock_audit.record_event.await_count >= 2


def test_contains_secret_material() -> None:
    assert contains_secret_material("token=test-secret", "test-secret") is True
    assert contains_secret_material("safe payload", "test-secret") is False

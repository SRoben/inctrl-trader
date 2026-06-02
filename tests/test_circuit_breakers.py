import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.circuit_breakers import (
    DAILY_BASELINE_DATE_KEY,
    DAILY_BASELINE_VALUE_KEY,
    calculate_daily_loss,
    check_circuit_breakers,
)
from app.config import Settings
from app.models import AppMetadata
from app.portfolio import apply_paper_trade, get_or_init_cash, set_cash


def _settings(**overrides: object) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "paper_initial_eur": 500,
        "max_daily_loss_eur": 50,
        "max_weekly_loss_eur": 150,
        "max_consecutive_losses": 5,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_fresh_paper_portfolio_does_not_trigger_daily_loss(db_session) -> None:
    settings = _settings()
    await get_or_init_cash(db_session, settings)

    result = await check_circuit_breakers(db_session, settings)

    assert result.ok is True
    loss = await calculate_daily_loss(db_session, settings)
    assert loss.pnl_eur == Decimal("0")
    assert loss.baseline_eur == loss.current_value_eur


@pytest.mark.asyncio
async def test_buy_does_not_false_trigger_daily_loss(db_session) -> None:
    settings = _settings(max_daily_loss_eur=50, max_position_size_eur=100)
    await get_or_init_cash(db_session, settings)
    await check_circuit_breakers(db_session, settings)

    await apply_paper_trade(
        db_session,
        settings,
        decision_id=str(uuid.uuid4()),
        correlation_id="corr-buy",
        market="BTC-EUR",
        side="buy",
        quantity=Decimal("0.001"),
        price=Decimal("100000"),
        fee_eur=Decimal("0.25"),
    )

    loss = await calculate_daily_loss(db_session, settings)
    assert loss.pnl_eur > Decimal("-50")
    assert loss.pnl_eur <= Decimal("0")

    result = await check_circuit_breakers(db_session, settings)
    assert result.ok is True


@pytest.mark.asyncio
async def test_portfolio_drop_triggers_daily_loss_with_details(db_session) -> None:
    settings = _settings(max_daily_loss_eur=50)
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    db_session.add(AppMetadata(key=DAILY_BASELINE_DATE_KEY, value=today.date().isoformat()))
    db_session.add(AppMetadata(key=DAILY_BASELINE_VALUE_KEY, value="500"))
    await set_cash(db_session, Decimal("440"))
    await db_session.flush()

    result = await check_circuit_breakers(db_session, settings, now=today)

    assert result.ok is False
    assert result.breaker_type == "daily_loss"
    assert result.context is not None
    assert result.context["daily_pnl_eur"] == "-60"
    assert result.context["baseline_eur"] == "500"
    assert result.context["current_value_eur"] == "440"
    assert "max_daily_loss_exceeded" in result.reason
    assert "daily_pnl_eur=-60" in result.reason


@pytest.mark.asyncio
async def test_daily_loss_uses_portfolio_value_not_cash_outflow(db_session) -> None:
    settings = _settings(max_daily_loss_eur=50, max_position_size_eur=100)
    await get_or_init_cash(db_session, settings)

    await apply_paper_trade(
        db_session,
        settings,
        decision_id=str(uuid.uuid4()),
        correlation_id="corr-flow",
        market="BTC-EUR",
        side="buy",
        quantity=Decimal("0.0009"),
        price=Decimal("100000"),
        fee_eur=Decimal("0.25"),
    )

    loss = await calculate_daily_loss(db_session, settings)

    assert loss.pnl_eur > Decimal("-50")
    assert loss.pnl_eur <= Decimal("0")
    assert loss.current_value_eur <= loss.baseline_eur

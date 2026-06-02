import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(255), nullable=False)
    event_source: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class AppMetadata(Base):
    __tablename__ = "app_metadata"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class MarketSnapshot(Base):
    __tablename__ = "market_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    market: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    bid: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    ask: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    last: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    spread_bps: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    volume_24h: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    fetched_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class TradingDecision(Base):
    __tablename__ = "trading_decisions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    strategy_name: Mapped[str] = mapped_column(String(128), nullable=False)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 6), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class OrderIntent(Base):
    __tablename__ = "order_intents"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_order_intents_idempotency_key"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    decision_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    expected_price: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    max_slippage_bps: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class ExecutionResult(Base):
    __tablename__ = "execution_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    fee_eur: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    slippage_bps: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class PaperTrade(Base):
    __tablename__ = "paper_trades"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    fee_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class PaperPortfolioPosition(Base):
    __tablename__ = "paper_portfolio_positions"

    market: Mapped[str] = mapped_column(String(32), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    avg_price_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    updated_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class PaperPortfolioSnapshot(Base):
    __tablename__ = "paper_portfolio_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    cash_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    total_value_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    positions_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class TaxExportRun(Base):
    __tablename__ = "tax_export_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)
    csv_content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class CircuitBreakerEvent(Base):
    __tablename__ = "circuit_breaker_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    breaker_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    triggered: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class ExchangeHealthEvent(Base):
    __tablename__ = "exchange_health_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    exchange: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    healthy: Mapped[bool] = mapped_column(Boolean, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class HistoricalCandle(Base):
    __tablename__ = "historical_candles"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "market",
            "timeframe",
            "candle_start_utc",
            name="uq_historical_candles_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    market: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    volume: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    candle_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collected_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy: Mapped[str] = mapped_column(String(128), nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class BacktestResult(Base):
    __tablename__ = "backtest_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    total_return: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    max_drawdown: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    win_rate: Mapped[Decimal] = mapped_column(Numeric(8, 6), nullable=False)
    profit_factor: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    average_win: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    average_loss: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    average_win_loss_ratio: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    number_of_trades: Mapped[int] = mapped_column(nullable=False)
    benchmark_return: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    excess_return: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    risk_adjusted_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class WalkForwardResult(Base):
    __tablename__ = "walk_forward_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy: Mapped[str] = mapped_column(String(128), nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    train_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    test_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    combined_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    train_trades: Mapped[int] = mapped_column(nullable=False)
    test_trades: Mapped[int] = mapped_column(nullable=False)
    max_drawdown: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    promoted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class StrategyWeight(Base):
    __tablename__ = "strategy_weights"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    strategy: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    weight: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    confidence_threshold: Mapped[Decimal] = mapped_column(Numeric(8, 6), nullable=False)
    evidence_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    promoted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    context_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class AssetWeight(Base):
    __tablename__ = "asset_weights"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    market: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    weight: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    drawdown_penalty: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    evidence_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    promoted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    context_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class SignalOutcome(Base):
    __tablename__ = "signal_outcomes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy: Mapped[str] = mapped_column(String(128), nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    pnl_eur: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    candle_index: Mapped[int] = mapped_column(nullable=False)
    outcome_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class BenchmarkResult(Base):
    __tablename__ = "benchmark_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    benchmark_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total_return: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class NarrativeEvidence(Base):
    __tablename__ = "narrative_evidence"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    narrative_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    conviction_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    expected_growth_score: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    relative_strength: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    catalyst_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    narrative_strength: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    liquidity_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    historical_evidence_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    risk_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    blocked: Mapped[bool] = mapped_column(Boolean, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class MacroEvent(Base):
    __tablename__ = "macro_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    category: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    sentiment_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    risk_impact: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    event_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingested_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class MarketCalendarEvent(Base):
    __tablename__ = "market_calendar_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    region: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    event_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_end_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    impact_level: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class MacroContextEvent(Base):
    __tablename__ = "macro_context_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    headline: Mapped[str] = mapped_column(String(512), nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    impact_hint: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    expires_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingested_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class MarketRegimeSnapshot(Base):
    __tablename__ = "market_regime_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    regime: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    tags_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class CorrelationSnapshot(Base):
    __tablename__ = "correlation_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    pairs_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    clusters_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    allocation_multiplier: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DataQualityEvent(Base):
    __tablename__ = "data_quality_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class AIClassification(Base):
    __tablename__ = "ai_classifications"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    headline: Mapped[str] = mapped_column(String(512), nullable=False)
    raw_input_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    classification_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    expires_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class AdaptiveRiskSnapshot(Base):
    __tablename__ = "adaptive_risk_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    risk_tier: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    profile_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DrawdownSnapshot(Base):
    __tablename__ = "drawdown_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    block_new_entries: Mapped[bool] = mapped_column(Boolean, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class CapitalPromotionSnapshot(Base):
    __tablename__ = "capital_promotion_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    recommended_capital_limit: Mapped[str] = mapped_column(String(64), nullable=False)
    current_status: Mapped[str] = mapped_column(String(64), nullable=False)
    checks_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class SignalOutcomeEvaluation(Base):
    __tablename__ = "signal_outcome_evaluations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    strategy_source: Mapped[str] = mapped_column(String(128), nullable=False)
    signal_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    current_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    max_runup_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    max_drawdown_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    holding_duration_seconds: Mapped[int | None] = mapped_column(nullable=True)
    evaluation_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class PerformanceSnapshot(Base):
    __tablename__ = "performance_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    snapshot_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class BenchmarkTrackingSnapshot(Base):
    __tablename__ = "benchmark_tracking_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    benchmark_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    return_pct: Mapped[Decimal] = mapped_column(Numeric(16, 8), nullable=False)
    start_value_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    end_value_eur: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class LiveReadinessSnapshot(Base):
    __tablename__ = "live_readiness_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    status: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    recommended_capital_limit: Mapped[str] = mapped_column(String(64), nullable=False)
    passed_checks_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    failed_checks_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    warnings_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    required_next_actions_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class OperationalEvent(Base):
    __tablename__ = "operational_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_source: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class HistoricalEvent(Base):
    __tablename__ = "historical_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    region: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=False,
    )
    metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class HistoricalEventImpact(Base):
    __tablename__ = "historical_event_impacts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("historical_events.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    asset: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    return_1d: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    return_7d: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    return_30d: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    volatility_change: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    drawdown: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DecisionAnalytics(Base):
    __tablename__ = "decision_analytics"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    top_candidate_market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    top_candidate_score: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    required_score: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    score_gap: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    rejected_candidates_count: Mapped[int] = mapped_column(nullable=False, default=0)
    blocked_candidates_count: Mapped[int] = mapped_column(nullable=False, default=0)
    historical_confidence: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    event_support_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    event_sample_count: Mapped[int | None] = mapped_column(nullable=True)
    data_quality_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    macro_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    regime_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    risk_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    allocation_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DecisionCandidateDiagnostic(Base):
    __tablename__ = "decision_candidate_diagnostics"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    decision_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    market: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    final_score: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    required_score: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    score_gap: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    rank: Mapped[int] = mapped_column(nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    top_positive_factors: Mapped[dict] = mapped_column(JSONB, nullable=False)
    top_negative_factors: Mapped[dict] = mapped_column(JSONB, nullable=False)
    blocking_reasons: Mapped[dict] = mapped_column(JSONB, nullable=False)
    historical_confidence: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    event_support_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    event_sample_count: Mapped[int | None] = mapped_column(nullable=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )



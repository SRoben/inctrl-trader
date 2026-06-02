"""paper trading core schema

Revision ID: 002
Revises: 001
Create Date: 2026-05-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "002"
down_revision: str | None = "001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("bid", sa.Numeric(24, 8), nullable=False),
        sa.Column("ask", sa.Numeric(24, 8), nullable=False),
        sa.Column("last", sa.Numeric(24, 8), nullable=False),
        sa.Column("spread_bps", sa.Numeric(12, 4), nullable=False),
        sa.Column("volume_24h", sa.Numeric(24, 8), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("fetched_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_market_snapshots_market", "market_snapshots", ["market"])
    op.create_index(
        "ix_market_snapshots_market_created_utc",
        "market_snapshots",
        ["market", "created_utc"],
    )

    op.create_table(
        "trading_decisions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("strategy_name", sa.String(length=128), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=True),
        sa.Column("confidence_score", sa.Numeric(8, 6), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("context_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_trading_decisions_decision_id", "trading_decisions", ["decision_id"], unique=True)
    op.create_index("ix_trading_decisions_correlation_id", "trading_decisions", ["correlation_id"])

    op.create_table(
        "order_intents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("expected_price", sa.Numeric(24, 8), nullable=False),
        sa.Column("max_slippage_bps", sa.Numeric(12, 4), nullable=False),
        sa.Column("execution_mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_order_intents_idempotency_key"),
    )
    op.create_index("ix_order_intents_decision_id", "order_intents", ["decision_id"])

    op.create_table(
        "execution_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=True),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=True),
        sa.Column("fee_eur", sa.Numeric(24, 8), nullable=True),
        sa.Column("slippage_bps", sa.Numeric(12, 4), nullable=True),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_execution_results_decision_id", "execution_results", ["decision_id"])
    op.create_index("ix_execution_results_idempotency_key", "execution_results", ["idempotency_key"])

    op.create_table(
        "paper_trades",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("fee_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_paper_trades_decision_id", "paper_trades", ["decision_id"])
    op.create_index("ix_paper_trades_correlation_id", "paper_trades", ["correlation_id"])

    op.create_table(
        "paper_portfolio_positions",
        sa.Column("market", sa.String(length=32), primary_key=True),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("avg_price_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column(
            "updated_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "paper_portfolio_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("cash_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column("total_value_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column("positions_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "tax_export_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("csv_content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_tax_export_runs_month", "tax_export_runs", ["month"])

    op.create_table(
        "circuit_breaker_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("breaker_type", sa.String(length=64), nullable=False),
        sa.Column("triggered", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("context_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_circuit_breaker_events_breaker_type", "circuit_breaker_events", ["breaker_type"])

    op.create_table(
        "exchange_health_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("exchange", sa.String(length=64), nullable=False),
        sa.Column("healthy", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_exchange_health_events_exchange", "exchange_health_events", ["exchange"])


def downgrade() -> None:
    op.drop_index("ix_exchange_health_events_exchange", table_name="exchange_health_events")
    op.drop_table("exchange_health_events")
    op.drop_index("ix_circuit_breaker_events_breaker_type", table_name="circuit_breaker_events")
    op.drop_table("circuit_breaker_events")
    op.drop_index("ix_tax_export_runs_month", table_name="tax_export_runs")
    op.drop_table("tax_export_runs")
    op.drop_table("paper_portfolio_snapshots")
    op.drop_table("paper_portfolio_positions")
    op.drop_index("ix_paper_trades_correlation_id", table_name="paper_trades")
    op.drop_index("ix_paper_trades_decision_id", table_name="paper_trades")
    op.drop_table("paper_trades")
    op.drop_index("ix_execution_results_idempotency_key", table_name="execution_results")
    op.drop_index("ix_execution_results_decision_id", table_name="execution_results")
    op.drop_table("execution_results")
    op.drop_index("ix_order_intents_decision_id", table_name="order_intents")
    op.drop_table("order_intents")
    op.drop_index("ix_trading_decisions_correlation_id", table_name="trading_decisions")
    op.drop_index("ix_trading_decisions_decision_id", table_name="trading_decisions")
    op.drop_table("trading_decisions")
    op.drop_index("ix_market_snapshots_market_created_utc", table_name="market_snapshots")
    op.drop_index("ix_market_snapshots_market", table_name="market_snapshots")
    op.drop_table("market_snapshots")

"""research foundation schema

Revision ID: 003
Revises: 002
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "003"
down_revision: str | None = "002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "historical_candles",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("open", sa.Numeric(24, 8), nullable=False),
        sa.Column("high", sa.Numeric(24, 8), nullable=False),
        sa.Column("low", sa.Numeric(24, 8), nullable=False),
        sa.Column("close", sa.Numeric(24, 8), nullable=False),
        sa.Column("volume", sa.Numeric(24, 8), nullable=False),
        sa.Column("candle_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("collected_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "exchange",
            "market",
            "timeframe",
            "candle_start_utc",
            name="uq_historical_candles_key",
        ),
    )
    op.create_index("ix_historical_candles_market", "historical_candles", ["market"])

    op.create_table(
        "backtest_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("strategy", sa.String(length=128), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("config_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_backtest_runs_run_id", "backtest_runs", ["run_id"], unique=True)

    op.create_table(
        "backtest_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("total_return", sa.Numeric(16, 8), nullable=False),
        sa.Column("max_drawdown", sa.Numeric(16, 8), nullable=False),
        sa.Column("win_rate", sa.Numeric(8, 6), nullable=False),
        sa.Column("profit_factor", sa.Numeric(16, 8), nullable=False),
        sa.Column("average_win", sa.Numeric(16, 8), nullable=False),
        sa.Column("average_loss", sa.Numeric(16, 8), nullable=False),
        sa.Column("average_win_loss_ratio", sa.Numeric(16, 8), nullable=False),
        sa.Column("number_of_trades", sa.Integer(), nullable=False),
        sa.Column("benchmark_return", sa.Numeric(16, 8), nullable=False),
        sa.Column("excess_return", sa.Numeric(16, 8), nullable=False),
        sa.Column("risk_adjusted_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_backtest_results_run_id", "backtest_results", ["run_id"])

    op.create_table(
        "walk_forward_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("strategy", sa.String(length=128), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("train_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("test_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("combined_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("train_trades", sa.Integer(), nullable=False),
        sa.Column("test_trades", sa.Integer(), nullable=False),
        sa.Column("max_drawdown", sa.Numeric(16, 8), nullable=False),
        sa.Column("promoted", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_walk_forward_results_run_id", "walk_forward_results", ["run_id"])

    op.create_table(
        "strategy_weights",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("strategy", sa.String(length=128), nullable=False),
        sa.Column("weight", sa.Numeric(16, 8), nullable=False),
        sa.Column("confidence_threshold", sa.Numeric(8, 6), nullable=False),
        sa.Column("evidence_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("promoted", sa.Boolean(), nullable=False),
        sa.Column("source_run_id", sa.String(length=64), nullable=False),
        sa.Column("context_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_strategy_weights_strategy", "strategy_weights", ["strategy"])

    op.create_table(
        "asset_weights",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("weight", sa.Numeric(16, 8), nullable=False),
        sa.Column("drawdown_penalty", sa.Numeric(16, 8), nullable=False),
        sa.Column("evidence_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("promoted", sa.Boolean(), nullable=False),
        sa.Column("source_run_id", sa.String(length=64), nullable=False),
        sa.Column("context_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_asset_weights_market", "asset_weights", ["market"])

    op.create_table(
        "signal_outcomes",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("strategy", sa.String(length=128), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("entry_price", sa.Numeric(24, 8), nullable=False),
        sa.Column("exit_price", sa.Numeric(24, 8), nullable=True),
        sa.Column("pnl_eur", sa.Numeric(24, 8), nullable=True),
        sa.Column("candle_index", sa.Integer(), nullable=False),
        sa.Column("outcome_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_signal_outcomes_run_id", "signal_outcomes", ["run_id"])

    op.create_table(
        "benchmark_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("benchmark_name", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("total_return", sa.Numeric(16, 8), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_benchmark_results_run_id", "benchmark_results", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_benchmark_results_run_id", table_name="benchmark_results")
    op.drop_table("benchmark_results")
    op.drop_index("ix_signal_outcomes_run_id", table_name="signal_outcomes")
    op.drop_table("signal_outcomes")
    op.drop_index("ix_asset_weights_market", table_name="asset_weights")
    op.drop_table("asset_weights")
    op.drop_index("ix_strategy_weights_strategy", table_name="strategy_weights")
    op.drop_table("strategy_weights")
    op.drop_index("ix_walk_forward_results_run_id", table_name="walk_forward_results")
    op.drop_table("walk_forward_results")
    op.drop_index("ix_backtest_results_run_id", table_name="backtest_results")
    op.drop_table("backtest_results")
    op.drop_index("ix_backtest_runs_run_id", table_name="backtest_runs")
    op.drop_table("backtest_runs")
    op.drop_index("ix_historical_candles_market", table_name="historical_candles")
    op.drop_table("historical_candles")

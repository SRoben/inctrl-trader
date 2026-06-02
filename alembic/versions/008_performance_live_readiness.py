"""performance and live readiness persistence

Revision ID: 008
Revises: 007
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "008"
down_revision: str | None = "007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "signal_outcome_evaluations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("strategy_source", sa.String(length=128), nullable=False),
        sa.Column("signal_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entry_price", sa.Numeric(24, 8), nullable=True),
        sa.Column("current_price", sa.Numeric(24, 8), nullable=True),
        sa.Column("max_runup_pct", sa.Numeric(12, 6), nullable=True),
        sa.Column("max_drawdown_pct", sa.Numeric(12, 6), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("holding_duration_seconds", sa.Integer(), nullable=True),
        sa.Column("evaluation_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("decision_id", name="uq_signal_outcome_evaluations_decision_id"),
    )
    op.create_index("ix_signal_outcome_evaluations_outcome", "signal_outcome_evaluations", ["outcome"])

    op.create_table(
        "performance_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("snapshot_type", sa.String(length=32), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_performance_snapshots_type", "performance_snapshots", ["snapshot_type"])

    op.create_table(
        "benchmark_tracking_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("benchmark_name", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("return_pct", sa.Numeric(16, 8), nullable=False),
        sa.Column("start_value_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column("end_value_eur", sa.Numeric(24, 8), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_benchmark_tracking_snapshots_name",
        "benchmark_tracking_snapshots",
        ["benchmark_name"],
    )

    op.create_table(
        "live_readiness_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("recommended_capital_limit", sa.String(length=64), nullable=False),
        sa.Column("passed_checks_json", postgresql.JSONB(), nullable=False),
        sa.Column("failed_checks_json", postgresql.JSONB(), nullable=False),
        sa.Column("warnings_json", postgresql.JSONB(), nullable=False),
        sa.Column("required_next_actions_json", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_live_readiness_snapshots_status", "live_readiness_snapshots", ["status"])

    op.create_table(
        "operational_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_source", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_operational_events_event_type", "operational_events", ["event_type"])


def downgrade() -> None:
    op.drop_index("ix_operational_events_event_type", table_name="operational_events")
    op.drop_table("operational_events")
    op.drop_index("ix_live_readiness_snapshots_status", table_name="live_readiness_snapshots")
    op.drop_table("live_readiness_snapshots")
    op.drop_index("ix_benchmark_tracking_snapshots_name", table_name="benchmark_tracking_snapshots")
    op.drop_table("benchmark_tracking_snapshots")
    op.drop_index("ix_performance_snapshots_type", table_name="performance_snapshots")
    op.drop_table("performance_snapshots")
    op.drop_index("ix_signal_outcome_evaluations_outcome", table_name="signal_outcome_evaluations")
    op.drop_table("signal_outcome_evaluations")

"""adaptive risk intelligence persistence

Revision ID: 006
Revises: 005
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "006"
down_revision: str | None = "005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "macro_context_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("headline", sa.String(length=512), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("region", sa.String(length=32), nullable=False),
        sa.Column("impact_hint", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(8, 4), nullable=False),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_macro_context_events_impact_hint", "macro_context_events", ["impact_hint"])

    op.create_table(
        "market_regime_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("regime", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(8, 4), nullable=False),
        sa.Column("tags_json", postgresql.JSONB(), nullable=False),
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
    op.create_index("ix_market_regime_snapshots_regime", "market_regime_snapshots", ["regime"])

    op.create_table(
        "correlation_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("pairs_json", postgresql.JSONB(), nullable=False),
        sa.Column("clusters_json", postgresql.JSONB(), nullable=False),
        sa.Column("allocation_multiplier", sa.Numeric(8, 4), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "data_quality_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("details_json", postgresql.JSONB(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "adaptive_risk_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("risk_tier", sa.String(length=32), nullable=False),
        sa.Column("profile_json", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_adaptive_risk_snapshots_risk_tier", "adaptive_risk_snapshots", ["risk_tier"])

    op.create_table(
        "drawdown_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("metrics_json", postgresql.JSONB(), nullable=False),
        sa.Column("block_new_entries", sa.Boolean(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "capital_promotion_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("recommended_capital_limit", sa.String(length=64), nullable=False),
        sa.Column("current_status", sa.String(length=64), nullable=False),
        sa.Column("checks_json", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("capital_promotion_snapshots")
    op.drop_table("drawdown_snapshots")
    op.drop_index("ix_adaptive_risk_snapshots_risk_tier", table_name="adaptive_risk_snapshots")
    op.drop_table("adaptive_risk_snapshots")
    op.drop_table("data_quality_events")
    op.drop_table("correlation_snapshots")
    op.drop_index("ix_market_regime_snapshots_regime", table_name="market_regime_snapshots")
    op.drop_table("market_regime_snapshots")
    op.drop_index("ix_macro_context_events_impact_hint", table_name="macro_context_events")
    op.drop_table("macro_context_events")

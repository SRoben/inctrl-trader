"""risk intelligence schema

Revision ID: 005
Revises: 004
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "005"
down_revision: str | None = "004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MACRO_CATEGORIES = (
    "fed",
    "cpi",
    "ppi",
    "jobs",
    "tariffs",
    "geopolitics",
    "etf_flows",
)


def upgrade() -> None:
    op.create_table(
        "macro_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("sentiment_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("risk_impact", sa.Numeric(8, 4), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("event_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_macro_events_category", "macro_events", ["category"])

    op.create_table(
        "market_calendar_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("region", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("event_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_end_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("impact_level", sa.String(length=16), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_market_calendar_events_region", "market_calendar_events", ["region"])


def downgrade() -> None:
    op.drop_index("ix_market_calendar_events_region", table_name="market_calendar_events")
    op.drop_table("market_calendar_events")
    op.drop_index("ix_macro_events_category", table_name="macro_events")
    op.drop_table("macro_events")

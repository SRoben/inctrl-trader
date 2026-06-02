"""alpha layer schema

Revision ID: 004
Revises: 003
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "004"
down_revision: str | None = "003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "narrative_evidence",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("narrative_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("conviction_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("expected_growth_score", sa.Numeric(16, 8), nullable=False),
        sa.Column("relative_strength", sa.Numeric(16, 8), nullable=False),
        sa.Column("catalyst_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("narrative_strength", sa.Numeric(8, 4), nullable=False),
        sa.Column("liquidity_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("historical_evidence_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("risk_score", sa.Numeric(8, 4), nullable=False),
        sa.Column("blocked", sa.Boolean(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("evidence_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_narrative_evidence_narrative_id", "narrative_evidence", ["narrative_id"])
    op.create_index("ix_narrative_evidence_market", "narrative_evidence", ["market"])


def downgrade() -> None:
    op.drop_index("ix_narrative_evidence_market", table_name="narrative_evidence")
    op.drop_index("ix_narrative_evidence_narrative_id", table_name="narrative_evidence")
    op.drop_table("narrative_evidence")

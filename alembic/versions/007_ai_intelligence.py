"""AI intelligence persistence

Revision ID: 007
Revises: 006
Create Date: 2026-05-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "007"
down_revision: str | None = "006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_classifications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("headline", sa.String(length=512), nullable=False),
        sa.Column("raw_input_json", postgresql.JSONB(), nullable=False),
        sa.Column("classification_json", postgresql.JSONB(), nullable=False),
        sa.Column("confidence", sa.Numeric(8, 4), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("rejection_reason", sa.String(length=256), nullable=True),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_ai_classifications_correlation_id", "ai_classifications", ["correlation_id"])
    op.create_index("ix_ai_classifications_accepted", "ai_classifications", ["accepted"])
    op.create_index("ix_ai_classifications_created_utc", "ai_classifications", ["created_utc"])


def downgrade() -> None:
    op.drop_index("ix_ai_classifications_created_utc", table_name="ai_classifications")
    op.drop_index("ix_ai_classifications_accepted", table_name="ai_classifications")
    op.drop_index("ix_ai_classifications_correlation_id", table_name="ai_classifications")
    op.drop_table("ai_classifications")

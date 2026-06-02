"""decision analytics persistence

Revision ID: 009
Revises: 008
Create Date: 2026-06-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "009"
down_revision: str | None = "008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    return table_name in inspect(bind).get_table_names()


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    indexes = inspect(bind).get_indexes(table_name)
    return any(index["name"] == index_name for index in indexes)


def _create_decision_analytics_table() -> None:
    if _table_exists("decision_analytics"):
        return
    op.create_table(
        "decision_analytics",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("top_candidate_market", sa.String(length=32), nullable=True),
        sa.Column("top_candidate_score", sa.Numeric(12, 4), nullable=True),
        sa.Column("required_score", sa.Numeric(12, 4), nullable=True),
        sa.Column("score_gap", sa.Numeric(12, 4), nullable=True),
        sa.Column("rejected_candidates_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked_candidates_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("data_quality_summary", postgresql.JSONB(), nullable=False),
        sa.Column("macro_summary", postgresql.JSONB(), nullable=False),
        sa.Column("regime_summary", postgresql.JSONB(), nullable=False),
        sa.Column("risk_summary", postgresql.JSONB(), nullable=False),
        sa.Column("allocation_summary", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("decision_id", name="uq_decision_analytics_decision_id"),
    )


def _create_decision_analytics_indexes() -> None:
    if not _table_exists("decision_analytics"):
        return
    if not _index_exists("decision_analytics", "ix_decision_analytics_status"):
        op.create_index("ix_decision_analytics_status", "decision_analytics", ["status"])
    if not _index_exists("decision_analytics", "ix_decision_analytics_created_utc"):
        op.create_index(
            "ix_decision_analytics_created_utc", "decision_analytics", ["created_utc"]
        )
    if not _index_exists("decision_analytics", "ix_decision_analytics_correlation_id"):
        op.create_index(
            "ix_decision_analytics_correlation_id",
            "decision_analytics",
            ["correlation_id"],
        )


def _create_decision_candidate_diagnostics_table() -> None:
    if _table_exists("decision_candidate_diagnostics"):
        return
    op.create_table(
        "decision_candidate_diagnostics",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("final_score", sa.Numeric(12, 4), nullable=False),
        sa.Column("required_score", sa.Numeric(12, 4), nullable=False),
        sa.Column("score_gap", sa.Numeric(12, 4), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("top_positive_factors", postgresql.JSONB(), nullable=False),
        sa.Column("top_negative_factors", postgresql.JSONB(), nullable=False),
        sa.Column("blocking_reasons", postgresql.JSONB(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "created_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )


def _create_decision_candidate_diagnostics_indexes() -> None:
    if not _table_exists("decision_candidate_diagnostics"):
        return
    if not _index_exists(
        "decision_candidate_diagnostics", "ix_decision_candidate_diagnostics_decision_id"
    ):
        op.create_index(
            "ix_decision_candidate_diagnostics_decision_id",
            "decision_candidate_diagnostics",
            ["decision_id"],
        )
    if not _index_exists(
        "decision_candidate_diagnostics", "ix_decision_candidate_diagnostics_market"
    ):
        op.create_index(
            "ix_decision_candidate_diagnostics_market",
            "decision_candidate_diagnostics",
            ["market"],
        )


def upgrade() -> None:
    _create_decision_analytics_table()
    _create_decision_analytics_indexes()
    _create_decision_candidate_diagnostics_table()
    _create_decision_candidate_diagnostics_indexes()


def downgrade() -> None:
    if _table_exists("decision_candidate_diagnostics"):
        op.drop_table("decision_candidate_diagnostics")
    if _table_exists("decision_analytics"):
        op.drop_table("decision_analytics")

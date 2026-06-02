"""historical event intelligence

Revision ID: 010
Revises: 009
Create Date: 2026-06-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "010"
down_revision: str | None = "009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(table_name: str) -> bool:
    return table_name in inspect(op.get_bind()).get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    if not _table_exists(table_name):
        return False
    return column_name in {col["name"] for col in inspect(op.get_bind()).get_columns(table_name)}


def _index_exists(table_name: str, index_name: str) -> bool:
    if not _table_exists(table_name):
        return False
    indexes = inspect(op.get_bind()).get_indexes(table_name)
    return any(index["name"] == index_name for index in indexes)


def upgrade() -> None:
    if not _table_exists("historical_events"):
        op.create_table(
            "historical_events",
            sa.Column(
                "id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("headline", sa.Text(), nullable=False),
            sa.Column("source", sa.String(length=128), nullable=False),
            sa.Column("region", sa.String(length=64), nullable=False),
            sa.Column("event_timestamp", sa.DateTime(timezone=True), nullable=False),
            sa.Column("metadata_json", postgresql.JSONB(), nullable=False),
            sa.Column(
                "created_utc",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
        )
    if _table_exists("historical_events"):
        if not _index_exists("historical_events", "ix_historical_events_event_type"):
            op.create_index("ix_historical_events_event_type", "historical_events", ["event_type"])
        if not _index_exists("historical_events", "ix_historical_events_region"):
            op.create_index("ix_historical_events_region", "historical_events", ["region"])
        if not _index_exists("historical_events", "ix_historical_events_event_timestamp"):
            op.create_index(
                "ix_historical_events_event_timestamp",
                "historical_events",
                ["event_timestamp"],
            )

    if not _table_exists("historical_event_impacts"):
        op.create_table(
            "historical_event_impacts",
            sa.Column(
                "id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("asset", sa.String(length=32), nullable=False),
            sa.Column("return_1d", sa.Numeric(12, 6), nullable=True),
            sa.Column("return_7d", sa.Numeric(12, 6), nullable=True),
            sa.Column("return_30d", sa.Numeric(12, 6), nullable=True),
            sa.Column("volatility_change", sa.Numeric(12, 6), nullable=True),
            sa.Column("drawdown", sa.Numeric(12, 6), nullable=True),
            sa.Column(
                "created_utc",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(["event_id"], ["historical_events.id"], ondelete="CASCADE"),
        )
    if _table_exists("historical_event_impacts"):
        if not _index_exists("historical_event_impacts", "ix_historical_event_impacts_event_id"):
            op.create_index(
                "ix_historical_event_impacts_event_id",
                "historical_event_impacts",
                ["event_id"],
            )
        if not _index_exists("historical_event_impacts", "ix_historical_event_impacts_asset"):
            op.create_index(
                "ix_historical_event_impacts_asset",
                "historical_event_impacts",
                ["asset"],
            )

    for table, column in (
        ("decision_analytics", "historical_confidence"),
        ("decision_analytics", "event_support_score"),
        ("decision_analytics", "event_sample_count"),
        ("decision_candidate_diagnostics", "historical_confidence"),
        ("decision_candidate_diagnostics", "event_support_score"),
        ("decision_candidate_diagnostics", "event_sample_count"),
    ):
        if _table_exists(table) and not _column_exists(table, column):
            col_type = sa.Integer() if column == "event_sample_count" else sa.Numeric(8, 4)
            op.add_column(table, sa.Column(column, col_type, nullable=True))


def downgrade() -> None:
    for table, column in (
        ("decision_candidate_diagnostics", "event_sample_count"),
        ("decision_candidate_diagnostics", "event_support_score"),
        ("decision_candidate_diagnostics", "historical_confidence"),
        ("decision_analytics", "event_sample_count"),
        ("decision_analytics", "event_support_score"),
        ("decision_analytics", "historical_confidence"),
    ):
        if _table_exists(table) and _column_exists(table, column):
            op.drop_column(table, column)

    if _table_exists("historical_event_impacts"):
        op.drop_table("historical_event_impacts")
    if _table_exists("historical_events"):
        op.drop_table("historical_events")

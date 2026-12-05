"""Recalculation of estimated costs after a price change (ADR-031 §4).

``usage_recalculation_jobs``: one row per ``POST /usage/prices/recalculate``; at most one job is queued or
running at a time (a partial unique index), listed in ``/jobs?type=usage``.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "usage_recalculation_jobs",
        sa.Column("id", PG_UUID, nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("requested_by", PG_UUID, nullable=True),
        sa.Column("events_updated", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_usage_recalculation_jobs_status"),
        ),
        sa.CheckConstraint("period_to >= period_from", name=op.f("ck_usage_recalculation_jobs_period")),
        sa.CheckConstraint("events_updated >= 0", name=op.f("ck_usage_recalculation_jobs_events_updated")),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_usage_recalculation_jobs_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_recalculation_jobs")),
    )
    op.create_index(
        "ix_usage_recalculation_jobs_created_at", "usage_recalculation_jobs", ["created_at", "id"]
    )
    op.create_index(
        "uq_usage_recalculation_jobs_active",
        "usage_recalculation_jobs",
        [sa.text("(true)")],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_usage_recalculation_jobs_active", table_name="usage_recalculation_jobs")
    op.drop_index("ix_usage_recalculation_jobs_created_at", table_name="usage_recalculation_jobs")
    op.drop_table("usage_recalculation_jobs")

"""Spending limits, their fired thresholds and in-app notifications (ADR-031 §9).

``usage_limits``: one monthly limit per scope and target (the installation has none). ``usage_limit_alerts``:
a threshold fires once per limit and calendar month. ``notifications``: one's own, kept 90 days; ``params``
holds identifiers, percentages and amounts only.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "usage_limits",
        sa.Column("id", PG_UUID, nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("scope_id", PG_UUID, nullable=True),
        sa.Column("period", sa.Text(), server_default=sa.text("'month'"), nullable=False),
        sa.Column("amount", sa.Numeric(24, 12), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("hard", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "thresholds",
            postgresql.ARRAY(sa.SmallInteger()),
            server_default=sa.text("'{50,80,100}'"),
            nullable=False,
        ),
        sa.Column("notify_email", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", PG_UUID, nullable=True),
        sa.Column("updated_by", PG_UUID, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "scope IN ('instance', 'provider', 'assistant', 'user')", name=op.f("ck_usage_limits_scope")
        ),
        sa.CheckConstraint(
            "(scope = 'instance') = (scope_id IS NULL)", name=op.f("ck_usage_limits_scope_target")
        ),
        sa.CheckConstraint("period = 'month'", name=op.f("ck_usage_limits_period")),
        sa.CheckConstraint("amount > 0 AND amount <= 1000000000000", name=op.f("ck_usage_limits_amount")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_usage_limits_currency")),
        sa.CheckConstraint(
            "cardinality(thresholds) BETWEEN 1 AND 10 AND 1 <= ALL (thresholds) AND 100 >= ALL (thresholds)",
            name=op.f("ck_usage_limits_thresholds"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_usage_limits_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_usage_limits_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_limits")),
    )
    op.create_index(
        "uq_usage_limits_target",
        "usage_limits",
        ["scope", "scope_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "usage_limit_alerts",
        sa.Column("limit_id", PG_UUID, nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("threshold", sa.SmallInteger(), nullable=False),
        sa.Column("fired_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("threshold BETWEEN 1 AND 100", name=op.f("ck_usage_limit_alerts_threshold")),
        sa.ForeignKeyConstraint(
            ["limit_id"],
            ["usage_limits.id"],
            name=op.f("fk_usage_limit_alerts_limit_id_usage_limits"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("limit_id", "month", "threshold", name=op.f("pk_usage_limit_alerts")),
    )
    op.create_table(
        "notifications",
        sa.Column("id", PG_UUID, nullable=False),
        sa.Column("user_id", PG_UUID, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('usage_limit_threshold', 'usage_limit_reached', 'billing_sync_failed')",
            name=op.f("ck_notifications_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notifications_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index("ix_notifications_user_created", "notifications", ["user_id", "created_at", "id"])
    op.create_index(
        "ix_notifications_unread",
        "notifications",
        ["user_id"],
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_notifications_created_at", table_name="notifications")
    op.drop_index("ix_notifications_unread", table_name="notifications")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("usage_limit_alerts")
    op.drop_index("uq_usage_limits_target", table_name="usage_limits")
    op.drop_table("usage_limits")

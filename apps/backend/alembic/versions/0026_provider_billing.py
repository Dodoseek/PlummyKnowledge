"""Billed amounts from the providers' billing APIs (ADR-031 §6).

``provider_billing_settings`` holds the admin key (a ``secret_references`` row of the new kind
``billing_admin_key``) and the sync state of one provider; ``provider_billing_costs`` holds the normalized
lines of the billing report, rewritten day by day by every sync.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)
SECRET_KINDS = "'ai_api_key', 'oauth_refresh_token', 'oauth_client_secret', 'smtp_password'"  # noqa: S105


def _secret_kinds(extra: str) -> None:
    op.drop_constraint(op.f("ck_secret_references_kind"), "secret_references", type_="check")
    op.create_check_constraint(
        op.f("ck_secret_references_kind"), "secret_references", f"kind IN ({SECRET_KINDS}{extra})"
    )


def upgrade() -> None:
    _secret_kinds(", 'billing_admin_key'")
    op.create_table(
        "provider_billing_settings",
        sa.Column("provider_id", PG_UUID, nullable=False),
        sa.Column("admin_key_secret_id", PG_UUID, nullable=True),
        sa.Column("scope_filter", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_status", sa.Text(), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("data_complete_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "last_sync_status IS NULL OR last_sync_status IN ('ok', 'failed')",
            name=op.f("ck_provider_billing_settings_last_sync_status"),
        ),
        sa.CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[a-z_]{1,64}$'",
            name=op.f("ck_provider_billing_settings_last_error_code"),
        ),
        sa.CheckConstraint(
            "char_length(scope_filter) BETWEEN 1 AND 200",
            name=op.f("ck_provider_billing_settings_scope_filter_length"),
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0", name=op.f("ck_provider_billing_settings_consecutive_failures")
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["ai_providers.id"],
            name=op.f("fk_provider_billing_settings_provider_id_ai_providers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["admin_key_secret_id"],
            ["secret_references.id"],
            name=op.f("fk_provider_billing_settings_admin_key_secret_id_secret_references"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("provider_id", name=op.f("pk_provider_billing_settings")),
    )
    op.create_index(
        "uq_provider_billing_settings_secret_id",
        "provider_billing_settings",
        ["admin_key_secret_id"],
        unique=True,
    )
    op.create_table(
        "provider_billing_costs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("provider_id", PG_UUID, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("line_item", sa.Text(), nullable=False),
        sa.Column("token_type", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("amount", sa.Numeric(24, 12), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_provider_billing_costs_currency")),
        sa.CheckConstraint(
            "char_length(line_item) BETWEEN 1 AND 300",
            name=op.f("ck_provider_billing_costs_line_item_length"),
        ),
        sa.CheckConstraint("char_length(scope) <= 200", name=op.f("ck_provider_billing_costs_scope_length")),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["ai_providers.id"],
            name=op.f("fk_provider_billing_costs_provider_id_ai_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_billing_costs")),
    )
    op.create_index(
        "uq_provider_billing_costs_line",
        "provider_billing_costs",
        ["provider_id", "day", "line_item", "token_type", "scope", "currency"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_provider_billing_costs_day", "provider_billing_costs", ["day"])


def downgrade() -> None:
    op.drop_index("ix_provider_billing_costs_day", table_name="provider_billing_costs")
    op.drop_index("uq_provider_billing_costs_line", table_name="provider_billing_costs")
    op.drop_table("provider_billing_costs")
    op.drop_index("uq_provider_billing_settings_secret_id", table_name="provider_billing_settings")
    op.drop_table("provider_billing_settings")
    op.execute("DELETE FROM secret_references WHERE kind = 'billing_admin_key'")
    _secret_kinds("")

"""The optional local embedding model BAAI/bge-m3 (ADR-043).

``local_models`` holds the state of the installation and the inference settings, ``ai_providers`` accepts the
type ``local_bge_m3``, ``instance_state`` names the embedding profile new knowledge bases get by default. Only
additions: nothing is downloaded, enabled or re-embedded. Downgrade refuses while the local provider exists.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TYPES = ("openai", "anthropic", "ollama", "openai_compatible")


def _provider_types(types: Sequence[str]) -> None:
    op.drop_constraint(op.f("ck_ai_providers_provider_type"), "ai_providers", type_="check")
    values = ", ".join(f"'{item}'" for item in types)
    op.create_check_constraint(
        op.f("ck_ai_providers_provider_type"), "ai_providers", f"provider_type IN ({values})"
    )


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "local_models",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'not_downloaded'"), nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column("downloaded_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("operation_id", uuid, nullable=True),
        sa.Column("lease_id", uuid, nullable=True),
        sa.Column("lease_expires_at", timestamp, nullable=True),
        sa.Column("requested_by", uuid, nullable=True),
        sa.Column("installed_at", timestamp, nullable=True),
        sa.Column("batch_size", sa.Integer(), server_default=sa.text("8"), nullable=False),
        sa.Column("max_tokens", sa.Integer(), server_default=sa.text("1024"), nullable=False),
        sa.Column("auto_unload_seconds", sa.Integer(), server_default=sa.text("600"), nullable=False),
        sa.Column("updated_at", timestamp, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("key ~ '^[a-z0-9-]{1,64}$'", name=op.f("ck_local_models_key_format")),
        sa.CheckConstraint(
            "status IN ('not_downloaded', 'downloading', 'verifying', 'installed', 'deleting', 'error')",
            name=op.f("ck_local_models_status"),
        ),
        sa.CheckConstraint(
            "stage IS NULL OR stage IN ('download', 'checksum', 'trial')", name=op.f("ck_local_models_stage")
        ),
        sa.CheckConstraint(
            "(status IN ('downloading', 'verifying', 'deleting')) = (operation_id IS NOT NULL)",
            name=op.f("ck_local_models_operation"),
        ),
        sa.CheckConstraint(
            "(status = 'installed') = (installed_at IS NOT NULL)", name=op.f("ck_local_models_installed_at")
        ),
        sa.CheckConstraint(
            "(status = 'error') = (error_code IS NOT NULL)", name=op.f("ck_local_models_error")
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z_]{1,64}$'",
            name=op.f("ck_local_models_error_code_format"),
        ),
        sa.CheckConstraint("downloaded_bytes >= 0", name=op.f("ck_local_models_downloaded_bytes")),
        sa.CheckConstraint("batch_size BETWEEN 1 AND 64", name=op.f("ck_local_models_batch_size")),
        sa.CheckConstraint("max_tokens BETWEEN 512 AND 8192", name=op.f("ck_local_models_max_tokens")),
        sa.CheckConstraint(
            "auto_unload_seconds = 0 OR auto_unload_seconds BETWEEN 30 AND 604800",
            name=op.f("ck_local_models_auto_unload_seconds"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_local_models_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_local_models")),
    )
    op.execute("INSERT INTO local_models (key) VALUES ('bge-m3')")
    _provider_types((*_TYPES, "local_bge_m3"))
    op.add_column("instance_state", sa.Column("default_embedding_config_id", uuid, nullable=True))
    op.create_foreign_key(
        op.f("fk_instance_state_default_embedding_config_id"),
        "instance_state",
        "embedding_provider_configs",
        ["default_embedding_config_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    used = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM ai_providers WHERE provider_type = 'local_bge_m3'"))
        .scalar_one()
    )
    if used:
        raise RuntimeError("The local embedding provider was activated: its profiles need this version")
    op.drop_constraint(
        op.f("fk_instance_state_default_embedding_config_id"), "instance_state", type_="foreignkey"
    )
    op.drop_column("instance_state", "default_embedding_config_id")
    _provider_types(_TYPES)
    op.drop_table("local_models")

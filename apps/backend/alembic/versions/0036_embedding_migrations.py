"""Moving knowledge bases to another embedding profile (ADR-042).

``embedding_migrations`` and ``embedding_migration_items`` (a knowledge base is in one running migration at
most), and the job kind ``embed`` (vectors of one more profile for an indexed version). Only additions: no
vector, chunk or document is changed.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("ingest", "reindex", "delete", "purge")


def _job_kinds(kinds: Sequence[str]) -> None:
    op.drop_constraint(op.f("ck_ingestion_jobs_kind"), "ingestion_jobs", type_="check")
    values = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint(op.f("ck_ingestion_jobs_kind"), "ingestion_jobs", f"kind IN ({values})")


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "embedding_migrations",
        sa.Column("id", uuid, nullable=False),
        sa.Column("target_config_id", uuid, nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'running'"), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("requested_by", uuid, nullable=True),
        sa.Column("created_at", timestamp, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", timestamp, server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", timestamp, nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_embedding_migrations_status"),
        ),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)", name=op.f("ck_embedding_migrations_finished_at")
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z_]{1,64}$'",
            name=op.f("ck_embedding_migrations_error_code_format"),
        ),
        sa.ForeignKeyConstraint(
            ["target_config_id"],
            ["embedding_provider_configs.id"],
            name=op.f("fk_embedding_migrations_target_config_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_embedding_migrations_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_migrations")),
    )
    op.create_index("ix_embedding_migrations_created_at_id", "embedding_migrations", ["created_at", "id"])
    op.create_table(
        "embedding_migration_items",
        sa.Column("migration_id", uuid, nullable=False),
        sa.Column("knowledge_base_id", uuid, nullable=False),
        sa.Column("previous_config_id", uuid, nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(
            ["migration_id"],
            ["embedding_migrations.id"],
            name=op.f("fk_embedding_migration_items_migration_id_embedding_migrations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_bases.id"],
            name=op.f("fk_embedding_migration_items_knowledge_base_id_knowledge_bases"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["previous_config_id"],
            ["embedding_provider_configs.id"],
            name=op.f("fk_embedding_migration_items_previous_config_id"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "migration_id", "knowledge_base_id", name=op.f("pk_embedding_migration_items")
        ),
    )
    op.create_index(
        "uq_embedding_migration_items_active",
        "embedding_migration_items",
        ["knowledge_base_id"],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    _job_kinds((*_KINDS, "embed"))


def downgrade() -> None:
    # Only the history of attempts goes; the vectors they wrote stay.
    op.execute("DELETE FROM ingestion_jobs WHERE kind = 'embed'")
    _job_kinds(_KINDS)
    op.drop_index("uq_embedding_migration_items_active", table_name="embedding_migration_items")
    op.drop_table("embedding_migration_items")
    op.drop_index("ix_embedding_migrations_created_at_id", table_name="embedding_migrations")
    op.drop_table("embedding_migrations")

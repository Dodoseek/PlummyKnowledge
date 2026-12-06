"""OAuth clients of the connectors configured in the interface (ADR-034).

- ``connector_settings``: one row per source type (``google_drive``, ``microsoft_365``) with the client ID,
  the tenant of Microsoft 365 and a reference to the client secret (``secret_references``, kind
  ``oauth_client_secret``). ``GOOGLE_OAUTH_*`` / ``MICROSOFT_OAUTH_*`` of the server configuration still win.
- The permission ``system.connectors.manage`` for the system role Administrator.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-06
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)
# UUIDv5 (URL namespace) of ``plummy:permission:system.connectors.manage``, the scheme of migration 0003.
CONNECTORS_MANAGE_ID = UUID("cb328b5b-dc4d-5349-bdf6-bc1d9f8988f5")
ADMIN_ROLE_KEY = "admin"


def upgrade() -> None:
    op.create_table(
        "connector_settings",
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=True),
        sa.Column("client_secret_id", PG_UUID, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", PG_UUID, nullable=True),
        sa.CheckConstraint(
            "source_type IN ('google_drive', 'microsoft_365')", name=op.f("ck_connector_settings_source_type")
        ),
        sa.CheckConstraint(
            "(source_type = 'microsoft_365') = (tenant_id IS NOT NULL)",
            name=op.f("ck_connector_settings_tenant"),
        ),
        sa.CheckConstraint(
            "char_length(client_id) BETWEEN 1 AND 256", name=op.f("ck_connector_settings_client_id_length")
        ),
        sa.ForeignKeyConstraint(
            ["client_secret_id"],
            ["secret_references.id"],
            name=op.f("fk_connector_settings_client_secret_id_secret_references"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_connector_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("source_type", name=op.f("pk_connector_settings")),
        sa.UniqueConstraint("client_secret_id", name=op.f("uq_connector_settings_client_secret_id")),
    )
    op.execute(
        sa.text(
            "INSERT INTO permissions (id, key, description) VALUES (:id, 'system.connectors.manage', "
            "'Configure the OAuth clients of external sources')"
        ).bindparams(sa.bindparam("id", CONNECTORS_MANAGE_ID, type_=PG_UUID))
    )
    op.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT id, :permission FROM roles WHERE key = :role"
        ).bindparams(
            sa.bindparam("permission", CONNECTORS_MANAGE_ID, type_=PG_UUID),
            sa.bindparam("role", ADMIN_ROLE_KEY),
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM permissions WHERE id = :id").bindparams(
            sa.bindparam("id", CONNECTORS_MANAGE_ID, type_=PG_UUID)
        )
    )
    # The client secrets go with their rows: drop the reference first, then the secrets, then the table.
    op.drop_constraint(
        op.f("fk_connector_settings_client_secret_id_secret_references"),
        "connector_settings",
        type_="foreignkey",
    )
    op.execute("DELETE FROM secret_references WHERE id IN (SELECT client_secret_id FROM connector_settings)")
    op.drop_table("connector_settings")

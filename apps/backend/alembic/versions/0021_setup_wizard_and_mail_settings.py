"""Setup wizard and mail settings in the database (ADR-028).

- ``mail_settings``: the relay typed in the setup wizard or on the administration page; the password is a
  ``secret_references`` row of the new kind ``smtp_password``.
- ``application_settings``: the typed singleton of ADR-006 §2, with the organization name only so far.
- ``instance_state`` keeps the progress of the wizard: the administrator waiting for the email code (the
  password as its hash) and the code (its hash, expiry, attempts, delivery state).
- The permission ``system.mail.manage`` for the system role Administrator.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-04
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)
# UUIDv5 (URL namespace) of ``plummy:permission:system.mail.manage``, the scheme of migration 0003.
MAIL_MANAGE_ID = UUID("416e9f71-17f1-5bca-a6ad-b5270e096aa5")
ADMIN_ROLE_KEY = "admin"
SECRET_KINDS = "'ai_api_key', 'oauth_refresh_token', 'oauth_client_secret'"  # noqa: S105 - kind names


def _secret_kinds(extra: str) -> None:
    op.drop_constraint(op.f("ck_secret_references_kind"), "secret_references", type_="check")
    op.create_check_constraint(
        op.f("ck_secret_references_kind"), "secret_references", f"kind IN ({SECRET_KINDS}{extra})"
    )


def upgrade() -> None:
    _secret_kinds(", 'smtp_password'")
    op.create_table(
        "mail_settings",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("security", sa.Text(), nullable=False),
        sa.Column("sender", sa.Text(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("password_secret_id", PG_UUID, nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", PG_UUID, nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_mail_settings_singleton")),
        sa.CheckConstraint("port BETWEEN 1 AND 65535", name=op.f("ck_mail_settings_port")),
        sa.CheckConstraint("security IN ('starttls', 'tls')", name=op.f("ck_mail_settings_security")),
        sa.CheckConstraint(
            "(username IS NULL) = (password_secret_id IS NULL)", name=op.f("ck_mail_settings_credentials")
        ),
        sa.ForeignKeyConstraint(
            ["password_secret_id"],
            ["secret_references.id"],
            name=op.f("fk_mail_settings_password_secret_id_secret_references"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_mail_settings_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mail_settings")),
    )
    op.create_table(
        "application_settings",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("settings_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("data", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", PG_UUID, nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_application_settings_singleton")),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_application_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_application_settings")),
    )
    op.execute("INSERT INTO application_settings (id) VALUES (1)")

    op.add_column("instance_state", sa.Column("setup_admin_email", postgresql.CITEXT(), nullable=True))
    op.add_column("instance_state", sa.Column("setup_admin_display_name", sa.Text(), nullable=True))
    op.add_column("instance_state", sa.Column("setup_admin_password_hash", sa.Text(), nullable=True))
    op.add_column("instance_state", sa.Column("setup_code_hash", sa.LargeBinary(), nullable=True))
    op.add_column(
        "instance_state", sa.Column("setup_code_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "instance_state",
        sa.Column("setup_code_attempts", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "instance_state", sa.Column("setup_code_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("instance_state", sa.Column("setup_code_delivery", sa.Text(), nullable=True))
    op.add_column(
        "instance_state", sa.Column("setup_mail_verified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_instance_state_setup_code_hash_length"),
        "instance_state",
        "setup_code_hash IS NULL OR octet_length(setup_code_hash) = 32",
    )
    op.create_check_constraint(
        op.f("ck_instance_state_setup_code_delivery"),
        "instance_state",
        "setup_code_delivery IS NULL OR setup_code_delivery IN ('pending', 'sent', 'failed')",
    )
    op.create_check_constraint(
        op.f("ck_instance_state_setup_code_attempts"), "instance_state", "setup_code_attempts >= 0"
    )

    op.execute(
        sa.text(
            "INSERT INTO permissions (id, key, description) VALUES (:id, 'system.mail.manage', "
            "'Change the outgoing mail settings')"
        ).bindparams(sa.bindparam("id", MAIL_MANAGE_ID, type_=PG_UUID))
    )
    op.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT id, :permission FROM roles WHERE key = :role"
        ).bindparams(
            sa.bindparam("permission", MAIL_MANAGE_ID, type_=PG_UUID), sa.bindparam("role", ADMIN_ROLE_KEY)
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM permissions WHERE id = :id").bindparams(
            sa.bindparam("id", MAIL_MANAGE_ID, type_=PG_UUID)
        )
    )
    for name in ("setup_code_attempts", "setup_code_delivery", "setup_code_hash_length"):
        op.drop_constraint(op.f(f"ck_instance_state_{name}"), "instance_state", type_="check")
    for column in (
        "setup_mail_verified_at",
        "setup_code_delivery",
        "setup_code_requested_at",
        "setup_code_attempts",
        "setup_code_expires_at",
        "setup_code_hash",
        "setup_admin_password_hash",
        "setup_admin_display_name",
        "setup_admin_email",
    ):
        op.drop_column("instance_state", column)
    op.drop_table("application_settings")
    # The relay password goes with its settings.
    op.drop_table("mail_settings")
    op.execute("DELETE FROM secret_references WHERE kind = 'smtp_password'")
    _secret_kinds("")

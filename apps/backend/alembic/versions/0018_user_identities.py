"""Identities of the corporate IdP and the sign-in method of a session (ADR-026, DATABASE_SCHEMA.md §3).

``user_identities`` links a user to the pair (``iss``, ``sub``) of an OpenID Connect provider: one identity
belongs to one user, and a user has at most one identity per issuer. After the first sign-in the user is
matched by this pair only, never by email again. ``sessions.auth_method`` records how a session was
established (existing sessions were all password sign-ins); ``identity_unlinked`` is the revoke reason of the
OIDC sessions of a user whose identity an administrator unlinks.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
REVOKE_REASONS = "'logout', 'superseded', 'admin', 'password_change', 'user_disabled'"


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _revoke_reasons(extra: str) -> None:
    op.drop_constraint(op.f("ck_sessions_revoke_reason"), "sessions", type_="check")
    op.create_check_constraint(
        op.f("ck_sessions_revoke_reason"), "sessions", f"revoke_reason IN ({REVOKE_REASONS}{extra})"
    )


def upgrade() -> None:
    op.create_table(
        "user_identities",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        _ck("user_identities", "issuer_length", "char_length(issuer) BETWEEN 1 AND 2048"),
        _ck("user_identities", "subject_length", "char_length(subject) BETWEEN 1 AND 255"),
        _ck("user_identities", "email_length", "email IS NULL OR char_length(email) <= 320"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_identities_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_identities")),
        sa.UniqueConstraint("issuer", "subject", name=op.f("uq_user_identities_issuer_subject")),
        sa.UniqueConstraint("user_id", "issuer", name=op.f("uq_user_identities_user_id_issuer")),
    )
    op.add_column(
        "sessions",
        sa.Column("auth_method", sa.Text(), server_default=sa.text("'password'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_sessions_auth_method"), "sessions", "auth_method IN ('password', 'oidc')"
    )
    _revoke_reasons(", 'identity_unlinked'")


def downgrade() -> None:
    # Before 0018 an administrator's revocation was the closest reason.
    op.execute("UPDATE sessions SET revoke_reason = 'admin' WHERE revoke_reason = 'identity_unlinked'")
    _revoke_reasons("")
    op.drop_constraint(op.f("ck_sessions_auth_method"), "sessions", type_="check")
    op.drop_column("sessions", "auth_method")
    op.drop_table("user_identities")

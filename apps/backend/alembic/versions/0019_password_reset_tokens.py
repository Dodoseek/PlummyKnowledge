"""Password reset by email (ADR-027 §2).

``password_reset_tokens`` holds the SHA-256 of the only reset link of a user (a new request replaces it); the
token itself exists only in the worker and in the message. ``password_reset`` is the revoke reason of the
sessions that a completed reset ends.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
REVOKE_REASONS = "'logout', 'superseded', 'admin', 'password_change', 'user_disabled', 'identity_unlinked'"


def _revoke_reasons(extra: str) -> None:
    op.drop_constraint(op.f("ck_sessions_revoke_reason"), "sessions", type_="check")
    op.create_check_constraint(
        op.f("ck_sessions_revoke_reason"), "sessions", f"revoke_reason IN ({REVOKE_REASONS}{extra})"
    )


def upgrade() -> None:
    op.create_table(
        "password_reset_tokens",
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name=op.f("ck_password_reset_tokens_token_hash_length")
        ),
        sa.CheckConstraint("expires_at > created_at", name=op.f("ck_password_reset_tokens_expiry")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_password_reset_tokens_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
    )
    op.create_index("ix_password_reset_tokens_expires_at", "password_reset_tokens", ["expires_at"])
    _revoke_reasons(", 'password_reset'")


def downgrade() -> None:
    # Before 0019 a password change was the closest reason.
    op.execute("UPDATE sessions SET revoke_reason = 'password_change' WHERE revoke_reason = 'password_reset'")
    _revoke_reasons("")
    op.drop_index("ix_password_reset_tokens_expires_at", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")

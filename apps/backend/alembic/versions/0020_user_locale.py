"""Interface language of a user (ADR-029 §4).

``users.locale`` is the language the user chose for the interface and for mail (``en``, ``ru``,
``pt-BR``); NULL means not chosen. The CHECK validates the format only: the catalogs belong to the frontend.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("locale", sa.Text(), nullable=True))
    op.create_check_constraint(op.f("ck_users_locale"), "users", "locale ~ '^[a-z]{2,3}(-[A-Z]{2})?$'")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_users_locale"), "users", type_="check")
    op.drop_column("users", "locale")

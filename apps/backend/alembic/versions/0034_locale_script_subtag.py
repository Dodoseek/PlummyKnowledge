"""Language tags with a script subtag (ADR-029 §4).

``users.locale`` and ``instance_state.setup_admin_locale`` also accept a script (``zh-Hans``, ``zh-Hant``,
``sr-Latn-RS``): language, then an optional script, then an optional region. Existing values stay valid.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "'^[a-z]{2,3}(-[A-Z]{2})?$'"
NEW = "'^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$'"
COLUMNS = (("users", "locale"), ("instance_state", "setup_admin_locale"))


def _replace(pattern: str) -> None:
    for table, column in COLUMNS:
        name = op.f(f"ck_{table}_{column}")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} ~ {pattern}")


def upgrade() -> None:
    _replace(NEW)


def downgrade() -> None:
    # A tag with a script does not fit the old format: clear it (the user picks the language again).
    for table, column in COLUMNS:
        op.execute(f"UPDATE {table} SET {column} = NULL WHERE {column} !~ {OLD}")  # noqa: S608
    _replace(OLD)

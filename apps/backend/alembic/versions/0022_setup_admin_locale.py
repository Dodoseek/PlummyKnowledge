"""Language chosen in the setup wizard (ADR-029 §3, §6).

``instance_state.setup_admin_locale`` keeps the language picked on the first step of the wizard while the
administrator waits for the email code: the code is mailed in it and the administrator's ``users.locale``
gets it. Cleared with the other ``setup_*`` fields when the instance is initialized.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("instance_state", sa.Column("setup_admin_locale", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_instance_state_setup_admin_locale"),
        "instance_state",
        "setup_admin_locale ~ '^[a-z]{2,3}(-[A-Z]{2})?$'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_instance_state_setup_admin_locale"), "instance_state", type_="check")
    op.drop_column("instance_state", "setup_admin_locale")

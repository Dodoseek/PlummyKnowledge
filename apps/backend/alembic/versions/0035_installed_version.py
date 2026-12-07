"""The installed version of the application (ADR-041 §6).

``instance_state.installed_version`` and ``installed_at``: written by ``migrate`` after the migrations
(``python -m plummy.cli upgrade record-version``). NULL until the first start of a version that records it.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("instance_state", sa.Column("installed_version", sa.Text(), nullable=True))
    op.add_column("instance_state", sa.Column("installed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_instance_state_installed_version"),
        "instance_state",
        r"installed_version ~ '^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(-dev\.[0-9]{1,9})?$'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_instance_state_installed_version"), "instance_state", type_="check")
    op.drop_column("instance_state", "installed_at")
    op.drop_column("instance_state", "installed_version")

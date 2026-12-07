"""Yandex Disk as an external source (ADR-040).

The source type ``yandex_disk`` in ``data_sources.type`` and ``connector_settings.source_type``. Downgrade
refuses while Yandex Disk sources or settings exist: removing them would lose data silently.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def upgrade() -> None:
    _replace("data_sources", "type", "type IN ('upload', 'google_drive', 'microsoft_365', 'yandex_disk')")
    _replace(
        "connector_settings",
        "source_type",
        "source_type IN ('google_drive', 'microsoft_365', 'yandex_disk')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    used = bind.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM data_sources WHERE type = 'yandex_disk')"
            " + (SELECT count(*) FROM connector_settings WHERE source_type = 'yandex_disk')"
        )
    ).scalar_one()
    if used:
        raise RuntimeError("Yandex Disk sources or settings exist: delete them before downgrading")
    _replace("data_sources", "type", "type IN ('upload', 'google_drive', 'microsoft_365')")
    _replace("connector_settings", "source_type", "source_type IN ('google_drive', 'microsoft_365')")

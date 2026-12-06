"""Links a cited chunk contains (audit SEC-05): the only addresses an answer may show as clickable links.

The model can write any URL into an answer, including one that carries data out in its query (a click
sends it). The backend stores, with each citation, the http(s) addresses that appear verbatim in the cited
chunk; the client makes a link clickable only when its address is one of them. Citations written before
this revision have none, so their links stay plain text.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "message_citations",
        sa.Column(
            "links",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )


def downgrade() -> None:
    op.drop_column("message_citations", "links")

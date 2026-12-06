"""The text revision behind the active chunks of a document version (ADR-036).

``document_versions.extraction_revision``: the revision of the parser output (``EXTRACTION_REVISIONS``) the
active chunk set was built from, set when the set is activated. ``NULL`` for versions indexed before it was
recorded (revision 1). Reindexing a ``ready`` version with an older revision parses the original again.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("document_versions", sa.Column("extraction_revision", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_document_versions_extraction_revision"),
        "document_versions",
        "extraction_revision IS NULL OR extraction_revision > 0",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_document_versions_extraction_revision"), "document_versions", type_="check")
    op.drop_column("document_versions", "extraction_revision")

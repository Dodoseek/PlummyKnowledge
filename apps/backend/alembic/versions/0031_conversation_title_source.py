"""Generated conversation titles (ADR-037).

``conversations.title_source``: ``auto`` (the start of the first question or the default title), ``generated``
(suggested by the model after the first answer) or ``user`` (set by its owner, never replaced). Existing
conversations stay ``auto``: none of them gets a generated title, since their first answer is behind them.
``ai_usage_events.operation`` gains ``conversation_title``.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPERATIONS = "'chat_answer', 'query_embedding', 'document_embedding', 'embedding_profile_test', 'evaluation'"


def _operations(extra: str) -> None:
    op.drop_constraint(op.f("ck_ai_usage_events_operation"), "ai_usage_events", type_="check")
    op.create_check_constraint(
        op.f("ck_ai_usage_events_operation"), "ai_usage_events", f"operation IN ({OPERATIONS}{extra})"
    )


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("title_source", sa.Text(), server_default=sa.text("'auto'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_conversations_title_source"),
        "conversations",
        "title_source IN ('auto', 'generated', 'user')",
    )
    _operations(", 'conversation_title'")


def downgrade() -> None:
    # The older schema has no such operation: its events and rollups go.
    op.execute("DELETE FROM ai_usage_rollups WHERE operation = 'conversation_title'")
    op.execute("DELETE FROM ai_usage_events WHERE operation = 'conversation_title'")
    _operations("")
    op.drop_constraint(op.f("ck_conversations_title_source"), "conversations", type_="check")
    op.drop_column("conversations", "title_source")

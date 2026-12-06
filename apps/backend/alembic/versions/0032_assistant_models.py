"""Chat model choice (ADR-038).

``assistant_models``: the extra chat models an assistant allows besides its main one
(``assistants.model_config_id``). ``conversations.model_config_id``: the model chosen in the conversation,
``NULL`` for the assistant's main model.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "assistant_models",
        sa.Column("assistant_id", UUID, nullable=False),
        sa.Column("model_config_id", UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["assistant_id"],
            ["assistants.id"],
            name=op.f("fk_assistant_models_assistant_id_assistants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["model_config_id"],
            ["model_configs.id"],
            name=op.f("fk_assistant_models_model_config_id_model_configs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("assistant_id", "model_config_id", name=op.f("pk_assistant_models")),
    )
    op.create_index("ix_assistant_models_model_config_id", "assistant_models", ["model_config_id"])
    op.add_column("conversations", sa.Column("model_config_id", UUID, nullable=True))
    op.create_foreign_key(
        op.f("fk_conversations_model_config_id_model_configs"),
        "conversations",
        "model_configs",
        ["model_config_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_conversations_model_config_id", "conversations", ["model_config_id"])


def downgrade() -> None:
    op.drop_index("ix_conversations_model_config_id", table_name="conversations")
    op.drop_constraint(
        op.f("fk_conversations_model_config_id_model_configs"), "conversations", type_="foreignkey"
    )
    op.drop_column("conversations", "model_config_id")
    op.drop_index("ix_assistant_models_model_config_id", table_name="assistant_models")
    op.drop_table("assistant_models")

"""AI usage accounting (ADR-031 §3): usage events, rollups for charts, the dated price list.

- ``ai_usage_events``: one row per provider call with the provider's own token counters and the IDs it served;
  no text. The runtime role may only insert and read, and update the three cost columns
  (``db grant-runtime``).
- ``ai_usage_rollups``: hourly and daily sums, rebuilt by window by the ``usage.rollup`` task.
- ``model_prices``: built-in prices of the recommended models, checked on 2026-12-05 against
  https://developers.openai.com/api/docs/pricing and https://platform.claude.com/docs/en/about-claude/pricing;
  local Ollama models cost nothing by default.
- ``generation_runs.usage_event_id`` and the permission ``usage.read`` (Administrator).

The revision follows ``0022``: ``0023`` is reserved by ADR-030, which re-links its chain when it lands.

Revision ID: 0024
Revises: 0022
Create Date: 2026-12-05
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PG_UUID = postgresql.UUID(as_uuid=True)
MONEY = sa.Numeric(24, 12)
PRICE = sa.Numeric(12, 6)
# UUIDv5 (URL namespace) of ``plummy:permission:usage.read``, the scheme of migration 0003.
USAGE_READ_ID = uuid.UUID("15f3782c-6e98-5beb-bc95-116c10c5065d")
ADMIN_ROLE_KEY = "admin"
PRICES_CHECKED = datetime(2026, 12, 5, tzinfo=UTC)

# provider_type, model_id, match, min_prompt_tokens, input, cached input, cache write, output
# (USD per 1M tokens)
BUILTIN_PRICES: tuple[tuple[str, str, str, int, str, str | None, str | None, str | None], ...] = (
    ("openai", "gpt-5-nano", "exact", 0, "0.05", "0.005", None, "0.40"),
    ("openai", "gpt-5-mini", "exact", 0, "0.25", "0.025", None, "2.00"),
    ("openai", "gpt-5", "exact", 0, "1.25", "0.125", None, "10.00"),
    ("openai", "text-embedding-3-small", "exact", 0, "0.02", None, None, None),
    ("openai", "text-embedding-3-large", "exact", 0, "0.13", None, None, None),
    # Haiku 5.5 is priced by prompt length: over 100 000 input tokens (cache included) the second row applies.
    ("anthropic", "claude-haiku-5-5", "exact", 0, "0.10", "0.01", "0.125", "0.50"),
    ("anthropic", "claude-haiku-5-5", "exact", 100_001, "0.50", "0.05", "0.625", "2.50"),
    ("anthropic", "claude-sonnet-5-5", "exact", 0, "2.00", "0.10", "2.50", "10.00"),
    ("anthropic", "claude-opus-5-5", "exact", 0, "4.00", "0.20", "5.00", "20.00"),
    ("ollama", "", "any", 0, "0", "0", "0", "0"),
)


def _price_id(row: tuple[str, str, str, int, str, str | None, str | None, str | None]) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"plummy:model_price:builtin:{row[0]}:{row[1]}:{row[3]}:2026-12-05")


def _decimal(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def upgrade() -> None:
    op.create_table(
        "model_prices",
        sa.Column("id", PG_UUID, nullable=False),
        sa.Column("provider_type", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("match", sa.Text(), server_default=sa.text("'exact'"), nullable=False),
        sa.Column("min_prompt_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("input_per_mtok", PRICE, nullable=False),
        sa.Column("cached_input_per_mtok", PRICE, nullable=True),
        sa.Column("cache_write_per_mtok", PRICE, nullable=True),
        sa.Column("output_per_mtok", PRICE, nullable=True),
        sa.Column("currency", sa.Text(), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("updated_by", PG_UUID, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("match IN ('exact', 'prefix', 'any')", name=op.f("ck_model_prices_match")),
        sa.CheckConstraint("source IN ('builtin', 'admin')", name=op.f("ck_model_prices_source")),
        sa.CheckConstraint("currency = 'USD'", name=op.f("ck_model_prices_currency")),
        sa.CheckConstraint("min_prompt_tokens >= 0", name=op.f("ck_model_prices_min_prompt_tokens")),
        sa.CheckConstraint(
            "input_per_mtok >= 0 AND coalesce(cached_input_per_mtok, 0) >= 0 "
            "AND coalesce(cache_write_per_mtok, 0) >= 0 AND coalesce(output_per_mtok, 0) >= 0",
            name=op.f("ck_model_prices_non_negative"),
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from", name=op.f("ck_model_prices_period")
        ),
        sa.CheckConstraint("(match = 'any') = (model_id = '')", name=op.f("ck_model_prices_any_model")),
        sa.CheckConstraint("char_length(model_id) <= 200", name=op.f("ck_model_prices_model_id_length")),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_model_prices_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prices")),
    )
    op.create_index("ix_model_prices_lookup", "model_prices", ["provider_type", "model_id", "effective_from"])

    def fk(column: str, table: str) -> sa.ForeignKeyConstraint:
        return sa.ForeignKeyConstraint(
            [column],
            [f"{table}.id"],
            name=op.f(f"fk_ai_usage_events_{column}_{table}"),
            ondelete="SET NULL",
        )

    op.create_table(
        "ai_usage_events",
        sa.Column("id", PG_UUID, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("provider_id", PG_UUID, nullable=True),
        sa.Column("provider_type", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("model_config_id", PG_UUID, nullable=True),
        sa.Column("embedding_profile_id", PG_UUID, nullable=True),
        sa.Column("user_id", PG_UUID, nullable=True),
        sa.Column("assistant_id", PG_UUID, nullable=True),
        sa.Column("conversation_id", PG_UUID, nullable=True),
        sa.Column("knowledge_base_id", PG_UUID, nullable=True),
        sa.Column("document_id", PG_UUID, nullable=True),
        sa.Column("job_id", PG_UUID, nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=True),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=True),
        sa.Column("compute_ms", sa.Integer(), nullable=True),
        sa.Column("tokens_unknown", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("estimated_cost", MONEY, nullable=True),
        sa.Column("currency", sa.Text(), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("price_id", PG_UUID, nullable=True),
        sa.Column("cost_calculated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_request_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "operation IN ('chat_answer', 'query_embedding', 'document_embedding', 'embedding_profile_test', "
            "'evaluation')",
            name=op.f("ck_ai_usage_events_operation"),
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed', 'cancelled')", name=op.f("ck_ai_usage_events_status")
        ),
        sa.CheckConstraint("currency = 'USD'", name=op.f("ck_ai_usage_events_currency")),
        sa.CheckConstraint(
            "coalesce(input_tokens, 0) >= 0 AND coalesce(output_tokens, 0) >= 0 "
            "AND coalesce(cached_input_tokens, 0) >= 0 AND coalesce(cache_write_tokens, 0) >= 0 "
            "AND coalesce(reasoning_tokens, 0) >= 0 AND coalesce(compute_ms, 0) >= 0",
            name=op.f("ck_ai_usage_events_counters"),
        ),
        sa.CheckConstraint(
            "tokens_unknown = (input_tokens IS NULL AND output_tokens IS NULL)",
            name=op.f("ck_ai_usage_events_tokens_unknown"),
        ),
        sa.CheckConstraint("char_length(model_id) <= 200", name=op.f("ck_ai_usage_events_model_id_length")),
        sa.CheckConstraint(
            "char_length(error_code) <= 64", name=op.f("ck_ai_usage_events_error_code_length")
        ),
        sa.CheckConstraint(
            "char_length(provider_request_id) <= 128", name=op.f("ck_ai_usage_events_request_id_length")
        ),
        fk("provider_id", "ai_providers"),
        fk("model_config_id", "model_configs"),
        fk("embedding_profile_id", "embedding_provider_configs"),
        fk("user_id", "users"),
        fk("assistant_id", "assistants"),
        fk("conversation_id", "conversations"),
        fk("knowledge_base_id", "knowledge_bases"),
        fk("document_id", "documents"),
        fk("job_id", "ingestion_jobs"),
        fk("price_id", "model_prices"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_events")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_ai_usage_events_idempotency_key")),
    )
    op.create_index(
        "ix_ai_usage_events_occurred_at", "ai_usage_events", ["occurred_at"], postgresql_using="brin"
    )
    for column in ("provider_id", "user_id", "assistant_id", "knowledge_base_id"):
        op.create_index(
            f"ix_ai_usage_events_{column}_occurred_at", "ai_usage_events", [column, "occurred_at"]
        )
    op.create_index("ix_ai_usage_events_occurred_at_id", "ai_usage_events", ["occurred_at", "id"])

    big = sa.BigInteger()
    op.create_table(
        "ai_usage_rollups",
        sa.Column("id", big, sa.Identity(always=False), nullable=False),
        sa.Column("granularity", sa.Text(), nullable=False),
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_id", PG_UUID, nullable=True),
        sa.Column("provider_type", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("assistant_id", PG_UUID, nullable=True),
        sa.Column("user_id", PG_UUID, nullable=True),
        sa.Column("knowledge_base_id", PG_UUID, nullable=True),
        *(
            sa.Column(name, big, nullable=False)
            for name in (
                "event_count",
                "tokens_unknown_count",
                "input_tokens",
                "cached_input_tokens",
                "cache_write_tokens",
                "output_tokens",
                "reasoning_tokens",
                "compute_ms",
            )
        ),
        sa.Column("estimated_cost", MONEY, nullable=False),
        sa.Column("cached_savings", MONEY, nullable=False),
        sa.Column("unpriced_input_tokens", big, nullable=False),
        sa.Column("unpriced_output_tokens", big, nullable=False),
        sa.CheckConstraint("granularity IN ('hour', 'day')", name=op.f("ck_ai_usage_rollups_granularity")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_rollups")),
    )
    op.create_index("ix_ai_usage_rollups_bucket", "ai_usage_rollups", ["granularity", "bucket_start"])

    op.add_column("generation_runs", sa.Column("usage_event_id", PG_UUID, nullable=True))
    op.create_foreign_key(
        op.f("fk_generation_runs_usage_event_id_ai_usage_events"),
        "generation_runs",
        "ai_usage_events",
        ["usage_event_id"],
        ["id"],
        ondelete="SET NULL",
    )

    prices = sa.table(
        "model_prices",
        sa.column("id", PG_UUID),
        sa.column("provider_type", sa.Text()),
        sa.column("model_id", sa.Text()),
        sa.column("match", sa.Text()),
        sa.column("min_prompt_tokens", sa.Integer()),
        sa.column("input_per_mtok", PRICE),
        sa.column("cached_input_per_mtok", PRICE),
        sa.column("cache_write_per_mtok", PRICE),
        sa.column("output_per_mtok", PRICE),
        sa.column("effective_from", sa.DateTime(timezone=True)),
        sa.column("source", sa.Text()),
    )
    op.bulk_insert(
        prices,
        [
            {
                "id": _price_id(row),
                "provider_type": row[0],
                "model_id": row[1],
                "match": row[2],
                "min_prompt_tokens": row[3],
                "input_per_mtok": Decimal(row[4]),
                "cached_input_per_mtok": _decimal(row[5]),
                "cache_write_per_mtok": _decimal(row[6]),
                "output_per_mtok": _decimal(row[7]),
                "effective_from": PRICES_CHECKED,
                "source": "builtin",
            }
            for row in BUILTIN_PRICES
        ],
    )

    op.execute(
        sa.text(
            "INSERT INTO permissions (id, key, description) VALUES (:id, 'usage.read', "
            "'View AI usage and cost statistics of the whole installation')"
        ).bindparams(sa.bindparam("id", USAGE_READ_ID, type_=PG_UUID))
    )
    op.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT id, :permission FROM roles WHERE key = :role"
        ).bindparams(
            sa.bindparam("permission", USAGE_READ_ID, type_=PG_UUID), sa.bindparam("role", ADMIN_ROLE_KEY)
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM permissions WHERE id = :id").bindparams(
            sa.bindparam("id", USAGE_READ_ID, type_=PG_UUID)
        )
    )
    op.drop_constraint(
        op.f("fk_generation_runs_usage_event_id_ai_usage_events"), "generation_runs", type_="foreignkey"
    )
    op.drop_column("generation_runs", "usage_event_id")
    op.drop_index("ix_ai_usage_rollups_bucket", table_name="ai_usage_rollups")
    op.drop_table("ai_usage_rollups")
    op.drop_index("ix_ai_usage_events_occurred_at_id", table_name="ai_usage_events")
    for column in ("provider_id", "user_id", "assistant_id", "knowledge_base_id"):
        op.drop_index(f"ix_ai_usage_events_{column}_occurred_at", table_name="ai_usage_events")
    op.drop_index("ix_ai_usage_events_occurred_at", table_name="ai_usage_events")
    op.drop_table("ai_usage_events")
    op.drop_index("ix_model_prices_lookup", table_name="model_prices")
    op.drop_table("model_prices")

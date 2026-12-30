from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from plummy.infrastructure.db.migrations import get_expected_heads
from tests.integration.conftest import Migrator

pytestmark = pytest.mark.integration


async def _query(database_url: str, sql: str) -> list[object]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql))).scalars().all())
    finally:
        await engine.dispose()


async def _extensions(database_url: str) -> set[object]:
    return set(await _query(database_url, "SELECT extname FROM pg_extension"))


async def _alembic_version_exists(database_url: str) -> bool:
    return await _query(database_url, "SELECT to_regclass('public.alembic_version') IS NOT NULL") == [True]


# --- least privilege (ADR-011) ----------------------------------------------------------------------------


async def test_application_role_is_not_a_superuser(database_url: str) -> None:
    rows = await _query(database_url, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    assert rows == [False], "migrations and the API must not run as a PostgreSQL superuser"


async def test_application_role_cannot_create_untrusted_objects(database_url: str) -> None:
    # A role without superuser privileges cannot, e.g., create an untrusted language or read server files.
    with pytest.raises(DBAPIError, match="permission denied"):
        await _query(database_url, "SELECT pg_read_file('/etc/hostname')")


# --- migrations -------------------------------------------------------------------------------------------


async def test_upgrade_on_prepared_database_reaches_head(migrator: Migrator, database_url: str) -> None:
    assert {"vector", "citext"} <= await _extensions(database_url)  # installed by the DBA step

    await migrator.upgrade()

    assert set(await _query(database_url, "SELECT version_num FROM alembic_version")) == set(
        get_expected_heads()
    )
    # pgvector and citext are usable by the application role.
    assert await _query(database_url, "SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector") == [1.0]
    assert await _query(database_url, "SELECT 'ABC'::citext = 'abc'::citext") == [True]


async def test_upgrade_fails_clearly_when_extensions_are_missing(
    bare_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrator = Migrator(bare_database_url, monkeypatch)
    assert {"vector", "citext"}.isdisjoint(await _extensions(bare_database_url))

    expected = r"not installed in this database: citext, vector.*extensions\.sql"
    with pytest.raises(RuntimeError, match=expected):
        await migrator.upgrade()

    # Nothing was created, and the migration did not try to install the extensions itself.
    assert {"vector", "citext"}.isdisjoint(await _extensions(bare_database_url))
    # Transactional DDL: the failed run leaves no version table behind.
    assert not await _alembic_version_exists(bare_database_url)


async def test_upgrade_is_idempotent(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    await migrator.upgrade()
    assert len(await _query(database_url, "SELECT version_num FROM alembic_version")) == 1


async def test_downgrade_to_base_keeps_extensions_and_upgrade_again(
    migrator: Migrator, database_url: str
) -> None:
    await migrator.upgrade()
    await migrator.downgrade("base")

    # Extensions belong to the DBA, not to migrations: downgrade never drops them.
    assert {"vector", "citext"} <= await _extensions(database_url)
    assert await _query(database_url, "SELECT count(*) FROM alembic_version") == [0]

    await migrator.upgrade()
    assert len(await _query(database_url, "SELECT version_num FROM alembic_version")) == 1


async def test_identity_tables_are_created(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    tables = await _query(
        database_url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    )
    assert tables == [
        "ai_providers",
        "ai_usage_events",
        "ai_usage_rollups",
        "alembic_version",
        "application_settings",
        "assistant_knowledge_bases",
        "assistant_models",
        "assistants",
        "audit_logs",
        "connector_settings",
        "conversations",
        "data_source_credentials",
        "data_sources",
        "document_chunks",
        "document_versions",
        "documents",
        "embedding_migration_items",
        "embedding_migrations",
        "embedding_provider_configs",
        "embeddings",
        "generation_runs",
        "group_roles",
        "groups",
        "ingestion_jobs",
        "instance_state",
        "knowledge_base_access",
        "knowledge_base_sources",
        "knowledge_bases",
        "local_models",
        "mail_settings",
        "message_citations",
        "messages",
        "model_configs",
        "model_prices",
        "notifications",
        "password_reset_tokens",
        "permissions",
        "provider_billing_costs",
        "provider_billing_settings",
        "role_permissions",
        "roles",
        "secret_references",
        "sessions",
        "sync_jobs",
        "usage_limit_alerts",
        "usage_limits",
        "usage_recalculation_jobs",
        "user_activation_tokens",
        "user_groups",
        "user_identities",
        "user_roles",
        "users",
    ]
    # Single-organization deployment (ADR-012): no tenant table and no tenant column anywhere.
    assert "organizations" not in tables
    columns = await _query(
        database_url,
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
        "AND column_name = 'organization_id'",
    )
    assert columns == []


async def test_models_match_migrated_schema(migrator: Migrator, database_url: str) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from plummy.infrastructure.db import models  # noqa: F401 - registers the tables
    from plummy.infrastructure.db.base import Base
    from plummy.infrastructure.db.migrations import include_object

    await migrator.upgrade()
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            # a runtime index of one embedding profile (ADR-017 §2) is not part of the migrated schema
            await connection.execute(
                text(
                    "CREATE INDEX ix_embeddings_hnsw_0123456789abcdef ON embeddings "
                    "USING hnsw ((embedding::vector(3)) vector_cosine_ops) "
                    "WHERE embedding_config_id = '00000000-0000-0000-0000-000000000000'"
                )
            )
            diff = await connection.run_sync(
                lambda sync: compare_metadata(
                    MigrationContext.configure(
                        sync, opts={"compare_type": True, "include_object": include_object}
                    ),
                    Base.metadata,
                )
            )
    finally:
        await engine.dispose()
    assert diff == []


async def test_rbac_seed_matches_domain_catalog(migrator: Migrator, database_url: str) -> None:
    from plummy.domain.identity import SYSTEM_ROLE_PERMISSIONS, Permission

    await migrator.upgrade()
    permissions = set(await _query(database_url, "SELECT key FROM permissions"))
    assert permissions == {p.value for p in Permission}
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT r.key, p.key FROM role_permissions rp JOIN roles r ON r.id = rp.role_id "
                        "JOIN permissions p ON p.id = rp.permission_id"
                    )
                )
            ).all()
    finally:
        await engine.dispose()
    seeded: dict[str, set[str]] = {}
    for role, permission in rows:
        seeded.setdefault(role, set()).add(permission)
    assert seeded == {role.value: {p.value for p in perms} for role, perms in SYSTEM_ROLE_PERMISSIONS.items()}


async def test_instance_state_is_a_singleton(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    assert await _query(database_url, "SELECT count(*) FROM instance_state WHERE initialized_at IS NULL") == [
        1
    ]
    with pytest.raises(DBAPIError, match=r"ck_instance_state_singleton|duplicate key"):
        await _query(database_url, "INSERT INTO instance_state (id) VALUES (2) RETURNING id")


async def test_upgrade_from_foundation_revision(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade("0001")  # the Foundation release schema
    await migrator.upgrade()
    assert await _query(database_url, "SELECT count(*) FROM roles") == [4]
    await migrator.downgrade("0001")
    tables = await _query(database_url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert tables == ["alembic_version"]


async def test_chunk_search_vector_is_generated_and_indexed(migrator: Migrator, database_url: str) -> None:
    # ADR-018: PostgreSQL computes the column with the russian configuration; the GIN index is valid.
    await migrator.upgrade()
    assert await _query(
        database_url,
        "SELECT attgenerated::text || ':' || pg_get_expr(d.adbin, d.adrelid) FROM pg_attribute a "
        "JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
        "WHERE a.attrelid = 'document_chunks'::regclass AND a.attname = 'search_vector'",
    ) == ["s:to_tsvector('russian'::regconfig, content)"]
    assert await _query(
        database_url,
        "SELECT i.indisvalid AND am.amname = 'gin' FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
        "JOIN pg_am am ON am.oid = c.relam WHERE c.relname = 'ix_document_chunks_search_vector'",
    ) == [True]


async def test_chunk_search_vector_downgrade_and_upgrade_again(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    await migrator.downgrade("0010")
    assert await _query(
        database_url,
        "SELECT count(*) FROM pg_attribute WHERE attrelid = 'document_chunks'::regclass "
        "AND attname = 'search_vector' AND NOT attisdropped",
    ) == [0]
    index_exists = "SELECT to_regclass('ix_document_chunks_search_vector') IS NOT NULL"
    assert await _query(database_url, index_exists) == [False]
    await migrator.upgrade()
    assert await _query(database_url, index_exists) == [True]


async def test_assistant_tables_link_and_protect(migrator: Migrator, database_url: str) -> None:
    # DATABASE_SCHEMA.md §5.3: a profile in use cannot be deleted, a model leaves deleted assistants;
    # links go with either side.
    await migrator.upgrade()
    actions = await _query(
        database_url,
        "SELECT conname::text || ':' || confdeltype::text FROM pg_constraint "
        "WHERE contype = 'f' AND conrelid IN ('assistants'::regclass, 'assistant_knowledge_bases'::regclass) "
        "ORDER BY conname",
    )
    assert actions == [
        "fk_assistant_knowledge_bases_assistant_id_assistants:c",
        "fk_assistant_knowledge_bases_knowledge_base_id_knowledge_bases:c",
        "fk_assistants_created_by_users:n",
        "fk_assistants_embedding_config_id_embedding_provider_configs:r",
        "fk_assistants_model_config_id_model_configs:n",
    ]
    assert await _query(
        database_url,
        "SELECT indexdef LIKE '%WHERE (deleted_at IS NULL)%' FROM pg_indexes "
        "WHERE indexname = 'uq_assistants_name_active'",
    ) == [True]


async def test_assistant_tables_downgrade_and_upgrade_again(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    await migrator.downgrade("0012")
    exists = (
        "SELECT to_regclass('assistants') IS NOT NULL OR to_regclass('assistant_knowledge_bases') IS NOT NULL"
    )
    assert await _query(database_url, exists) == [False]
    await migrator.upgrade()
    assert await _query(database_url, exists) == [True]


async def test_chat_tables_keep_history_apart_from_documents(migrator: Migrator, database_url: str) -> None:
    # DATABASE_SCHEMA.md §6: conversations go with their user, history never blocks deleting a model or a
    # profile, and citations do not reference documents (a purge leaves the snapshot).
    await migrator.upgrade()
    actions = await _query(
        database_url,
        "SELECT conname::text || ':' || confdeltype::text FROM pg_constraint "
        "WHERE contype = 'f' AND conrelid IN ('conversations'::regclass, 'messages'::regclass, "
        "'message_citations'::regclass, 'generation_runs'::regclass) ORDER BY conname",
    )
    assert actions == [
        "fk_conversations_assistant_id_assistants:r",
        "fk_conversations_model_config_id_model_configs:n",  # the choice falls back to the main model
        "fk_conversations_user_id_users:c",
        "fk_generation_runs_assistant_id_assistants:r",
        "fk_generation_runs_conversation_id_conversations:c",
        "fk_generation_runs_embedding_config_id_embedding_provid_c1b8:n",  # shortened to 63 characters
        "fk_generation_runs_message_id_messages:c",
        "fk_generation_runs_model_config_id_model_configs:n",
        "fk_generation_runs_usage_event_id_ai_usage_events:n",  # the usage event outlives its run (ADR-031)
        "fk_message_citations_message_id_messages:c",
        "fk_messages_conversation_id_conversations:c",
    ]
    assert await _query(
        database_url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'uq_messages_conversation_id_client_message_id'",
    ) == ["UNIQUE (conversation_id, client_message_id)"]


async def test_chat_tables_downgrade_and_upgrade_again(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    await migrator.downgrade("0013")
    exists = "SELECT to_regclass('conversations') IS NOT NULL OR to_regclass('generation_runs') IS NOT NULL"
    assert await _query(database_url, exists) == [False]
    await migrator.upgrade()
    assert await _query(database_url, exists) == [True]


async def test_source_sync_tables_link_and_protect(migrator: Migrator, database_url: str) -> None:
    # ADR-020: credentials and jobs go with their source; a secret in use cannot be deleted; one knowledge
    # base per source; at most one queued or running sync job per source.
    await migrator.upgrade()
    actions = await _query(
        database_url,
        "SELECT conname::text || ':' || confdeltype::text FROM pg_constraint "
        "WHERE contype = 'f' AND conrelid IN ('data_source_credentials'::regclass, 'sync_jobs'::regclass) "
        "ORDER BY conname",
    )
    assert actions == [
        "fk_data_source_credentials_connected_by_users:n",
        "fk_data_source_credentials_data_source_id_data_sources:c",
        "fk_data_source_credentials_secret_ref_id_secret_references:r",
        "fk_sync_jobs_data_source_id_data_sources:c",
        "fk_sync_jobs_requested_by_users:n",
    ]
    assert await _query(
        database_url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'uq_knowledge_base_sources_data_source_id'",
    ) == ["UNIQUE (data_source_id)"]
    assert await _query(
        database_url,
        "SELECT indexdef LIKE '%UNIQUE%' AND indexdef LIKE '%status = ANY%' FROM pg_indexes "
        "WHERE indexname = 'sync_jobs_one_active_per_source'",
    ) == [True]


_SOURCE = "00000000-0000-0000-0000-0000000000a1"
_JOB = text(
    "INSERT INTO sync_jobs (id, data_source_id, trigger, mode, status, error_code) "
    "VALUES (gen_random_uuid(), :source, 'manual', 'incremental', :status, :code)"
)


async def test_one_active_sync_job_per_source(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO data_sources (id, type, name, status) "
                    "VALUES (:source, 'google_drive', 'Drive', 'active')"
                ),
                {"source": _SOURCE},
            )
            for status in ("succeeded", "queued"):
                await connection.execute(_JOB, {"source": _SOURCE, "status": status, "code": None})
        with pytest.raises(DBAPIError, match="sync_jobs_one_active_per_source"):
            async with engine.begin() as connection:
                await connection.execute(_JOB, {"source": _SOURCE, "status": "running", "code": None})
        with pytest.raises(DBAPIError, match="ck_sync_jobs_error_code_format"):
            async with engine.begin() as connection:
                await connection.execute(
                    _JOB, {"source": _SOURCE, "status": "failed", "code": "Not Found: report.pdf"}
                )
        with pytest.raises(DBAPIError, match="ck_data_sources_sync_interval"):
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE data_sources SET sync_interval_minutes = 1 WHERE id = :source"),
                    {"source": _SOURCE},
                )
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM data_sources WHERE id = :source"), {"source": _SOURCE})
            remaining = await connection.scalar(text("SELECT count(*) FROM sync_jobs"))
        assert remaining == 0
    finally:
        await engine.dispose()


async def test_source_sync_downgrade_and_upgrade_again(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade()
    await migrator.downgrade("0014")
    exists = (
        "SELECT to_regclass('sync_jobs') IS NOT NULL OR to_regclass('data_source_credentials') IS NOT NULL"
    )
    assert await _query(database_url, exists) == [False]
    columns = (
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'data_sources' AND column_name = 'sync_cursor'"
    )
    assert await _query(database_url, columns) == [0]
    await migrator.upgrade()
    assert await _query(database_url, exists) == [True]
    assert await _query(database_url, columns) == [1]


_DOCUMENT = text(
    "INSERT INTO documents (id, data_source_id, external_id, filename, deleted_at, deletion_reason) "
    "VALUES (gen_random_uuid(), :source, 'drive-file-1', 'a.txt', :deleted, :reason)"
)


async def test_external_ids_are_unique_among_live_documents(migrator: Migrator, database_url: str) -> None:
    # 0016: a file restored in the source gets a new document beside the deleted one waiting for its purge.
    await migrator.upgrade()
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO data_sources (id, type, name, status) "
                    "VALUES (:source, 'google_drive', 'Drive', 'active')"
                ),
                {"source": _SOURCE},
            )
            await connection.execute(
                _DOCUMENT,
                {
                    "source": _SOURCE,
                    "deleted": datetime(2026, 11, 26, tzinfo=UTC),
                    "reason": "remote_deleted",
                },
            )
            await connection.execute(_DOCUMENT, {"source": _SOURCE, "deleted": None, "reason": None})
        with pytest.raises(DBAPIError, match="uq_documents_live_external_id"):
            async with engine.begin() as connection:
                await connection.execute(_DOCUMENT, {"source": _SOURCE, "deleted": None, "reason": None})
    finally:
        await engine.dispose()


async def test_live_external_id_index_downgrade_and_upgrade_again(
    migrator: Migrator, database_url: str
) -> None:
    await migrator.upgrade()
    await migrator.downgrade("0015")
    constraint = (
        "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_documents_data_source_id_external_id'"
    )
    index = "SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_documents_live_external_id'"
    assert (await _query(database_url, constraint), await _query(database_url, index)) == ([1], [0])
    await migrator.upgrade()
    assert (await _query(database_url, constraint), await _query(database_url, index)) == ([0], [1])


_USER = "INSERT INTO users (id, email, display_name) VALUES (CAST(:id AS uuid), :email, 'U')"
_IDENTITY = (
    "INSERT INTO user_identities (id, user_id, issuer, subject) "
    "VALUES (gen_random_uuid(), CAST(:user AS uuid), :issuer, :subject)"
)
_ADA, _GRACE = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
_ISSUER = "https://id.example.com/realms/acme"


async def test_an_identity_belongs_to_one_user_and_a_user_has_one_per_issuer(
    migrator: Migrator, database_url: str
) -> None:
    """ADR-026 §4: (issuer, subject) is unique, and so is (user, issuer); identities go with the user."""
    await migrator.upgrade()
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            for user_id, email in ((_ADA, "ada@example.com"), (_GRACE, "grace@example.com")):
                await connection.execute(text(_USER), {"id": user_id, "email": email})
            await connection.execute(text(_IDENTITY), {"user": _ADA, "issuer": _ISSUER, "subject": "ada"})
            # Another issuer may link the same user.
            await connection.execute(
                text(_IDENTITY), {"user": _ADA, "issuer": "https://other.example.com", "subject": "ada"}
            )
        cases = [
            ({"user": _GRACE, "issuer": _ISSUER, "subject": "ada"}, "uq_user_identities_issuer_subject"),
            ({"user": _ADA, "issuer": _ISSUER, "subject": "ada-2"}, "uq_user_identities_user_id_issuer"),
            ({"user": _GRACE, "issuer": _ISSUER, "subject": ""}, "ck_user_identities_subject_length"),
            ({"user": _GRACE, "issuer": _ISSUER, "subject": "s" * 256}, "ck_user_identities_subject_length"),
        ]
        for values, constraint in cases:
            with pytest.raises(DBAPIError, match=constraint):
                async with engine.begin() as connection:
                    await connection.execute(text(_IDENTITY), values)
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM users WHERE id = CAST(:id AS uuid)"), {"id": _ADA})
        assert await _query(database_url, "SELECT count(*) FROM user_identities") == [0]
    finally:
        await engine.dispose()


async def test_sessions_record_the_sign_in_method(migrator: Migrator, database_url: str) -> None:
    await migrator.upgrade("0017")
    engine = create_async_engine(database_url)
    session = (
        "INSERT INTO sessions (id, user_id, token_hash, last_seen_at, expires_at{extra}) "
        "VALUES (gen_random_uuid(), CAST(:user AS uuid), :hash, now(), now() + interval '1 hour'{values})"
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(text(_USER), {"id": _ADA, "email": "ada@example.com"})
            await connection.execute(
                text(session.format(extra="", values="")), {"user": _ADA, "hash": b"\x01" * 32}
            )
        await migrator.upgrade()
        # Sessions from before 0018 were password sign-ins.
        assert await _query(database_url, "SELECT auth_method FROM sessions") == ["password"]
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    session.format(
                        extra=", auth_method, revoked_at, revoke_reason",
                        values=", 'oidc', now(), 'identity_unlinked'",
                    )
                ),
                {"user": _ADA, "hash": b"\x02" * 32},
            )
        with pytest.raises(DBAPIError, match="ck_sessions_auth_method"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(session.format(extra=", auth_method", values=", 'saml'")),
                    {"user": _ADA, "hash": b"\x03" * 32},
                )
        await migrator.downgrade("0017")
        assert await _query(database_url, "SELECT to_regclass('public.user_identities') IS NULL") == [True]
        # The unlink revocation falls back to an administrator's revocation.
        assert await _query(
            database_url, "SELECT revoke_reason FROM sessions WHERE revoked_at IS NOT NULL"
        ) == ["admin"]
        await migrator.upgrade()
        assert await _query(database_url, "SELECT auth_method FROM sessions ORDER BY auth_method") == [
            "password",
            "password",
        ]
    finally:
        await engine.dispose()

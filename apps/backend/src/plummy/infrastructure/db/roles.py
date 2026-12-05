"""Database roles (ADR-024, ADR-033): the privileges of the service roles and the startup checks.

``migrate`` connects as the schema owner and calls :func:`grant_runtime` (and :func:`grant_ingestion` when an
ingestion role is configured) after ``alembic upgrade head``. The services connect as the runtime role: DML on
the application tables, nothing else, and on the append-only tables only what is listed in
:data:`RESTRICTED_TABLES`. ``worker-ingestion``, which parses untrusted files, connects as the ingestion role:
read access to the few tables of the extract phase and updates of their status columns only
(:data:`INGESTION_PRIVILEGES`). Every grant is rebuilt from scratch each run, so the privileges are the same
after a restore with ``--no-privileges``, after a revision that added a table and after manual changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

FULL_DML: Final = ("SELECT", "INSERT", "UPDATE", "DELETE")

# Tables the runtime role may not change freely. Every other table of the schema gets FULL_DML.
RESTRICTED_TABLES: Final[dict[str, tuple[str, ...]]] = {
    "audit_logs": ("SELECT", "INSERT"),  # append-only: retention runs as the owner (ADR-024 §6)
    # Facts of a provider call never change; only its estimated cost is (re)calculated (ADR-031 §3).
    "ai_usage_events": ("SELECT", "INSERT", "UPDATE (estimated_cost, price_id, cost_calculated_at)"),
    "alembic_version": ("SELECT",),  # readiness compares it with the shipped heads
}

# The extract phase (ADR-008 stages 2-7, ADR-033): what worker-ingestion reads and the status columns it sets.
# Nothing else of the schema: no users, roles, access grants, sessions, chunks, secrets or audit log. A new
# table gets nothing here, so a code change that needs more fails in tests instead of widening the role.
INGESTION_PRIVILEGES: Final[dict[str, tuple[str, ...]]] = {
    "ingestion_jobs": (
        "SELECT",
        "UPDATE (status, stage, result, attempt, error_code, error_message, started_at, finished_at, "
        "updated_at, celery_task_id)",
    ),
    "documents": ("SELECT", "UPDATE (processing_status, mime_type, updated_at)"),
    "document_versions": (
        "SELECT",
        "UPDATE (status, error_code, error_message, processed_at, updated_at, mime_type, "
        "extracted_storage_key, parser, page_count)",
    ),
    "data_sources": ("SELECT",),
    "knowledge_bases": ("SELECT",),
    "knowledge_base_sources": ("SELECT",),
    "alembic_version": ("SELECT",),
}

# The only DDL the runtime role can trigger: the schema owner's SECURITY DEFINER functions of revision 0017,
# which build or drop the HNSW index of a stored embedding profile (ADR-017 §2).
EXECUTABLE_FUNCTIONS: Final = (
    "plummy_ensure_vector_index(uuid)",
    "plummy_drop_vector_index(uuid)",
)

# Relations of the schema the owner can grant on: tables, partitioned tables, views, materialized views.
_RELATIONS = """
SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND pg_has_role(c.relowner, 'USAGE')
ORDER BY c.relname
"""


class RuntimeRoleError(Exception):
    """The runtime role is missing or is not separate from the owner. The message names no credentials."""


@dataclass(frozen=True, slots=True)
class GrantReport:
    role: str
    tables: int
    restricted: tuple[str, ...]


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


async def _check_role(connection: AsyncConnection, role: str) -> None:
    row = (
        await connection.execute(
            text(
                "SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb, "
                "pg_has_role(r.oid, current_user, 'MEMBER') OR r.rolname = current_user "
                "FROM pg_roles r WHERE r.rolname = :role"
            ),
            {"role": role},
        )
    ).first()
    if row is None:
        raise RuntimeRoleError(
            f"database role {role!r} does not exist: the database administrator creates it once "
            "(docs/DEPLOYMENT.md §6.1, deploy/scripts/split-db-roles.sh)"
        )
    superuser, bypass_rls, create_role, create_db, owner_member = row
    if owner_member:
        raise RuntimeRoleError(f"database role {role!r} is the schema owner or a member of it (ADR-024 §1)")
    if superuser or bypass_rls or create_role or create_db:
        raise RuntimeRoleError(
            f"database role {role!r} must be NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB (ADR-024 §1)"
        )


async def _reset(connection: AsyncConnection, quoted: str) -> list[str]:
    """Statements that leave ``quoted`` with ``CONNECT`` and ``USAGE`` on the schema and nothing else."""
    database = _quote((await connection.execute(text("SELECT current_database()"))).scalar_one())
    return [
        f"REVOKE ALL ON DATABASE {database} FROM PUBLIC",
        f"REVOKE ALL ON DATABASE {database} FROM {quoted}",
        f"GRANT CONNECT ON DATABASE {database} TO {quoted}",
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"REVOKE ALL ON SCHEMA public FROM {quoted}",
        f"GRANT USAGE ON SCHEMA public TO {quoted}",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {quoted}",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {quoted}",
        f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM {quoted}",
    ]


async def grant_runtime(engine: AsyncEngine, role: str) -> GrantReport:
    """Reset the runtime role's privileges to exactly those of ADR-024 §2, in one transaction."""
    quoted = _quote(role)
    async with engine.begin() as connection:
        await _check_role(connection, role)
        relations = list((await connection.execute(text(_RELATIONS))).scalars())
        statements = await _reset(connection, quoted)
        statements.append(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {quoted}")
        for function in EXECUTABLE_FUNCTIONS:
            if (
                await connection.execute(text("SELECT to_regprocedure(:f)"), {"f": f"public.{function}"})
            ).scalar():
                statements.append(f"GRANT EXECUTE ON FUNCTION public.{function} TO {quoted}")
        for relation in relations:
            privileges = RESTRICTED_TABLES.get(relation, FULL_DML)
            statements.append(f"GRANT {', '.join(privileges)} ON TABLE public.{_quote(relation)} TO {quoted}")
        for statement in statements:
            await connection.execute(text(statement))
    restricted = tuple(sorted(name for name in RESTRICTED_TABLES if name in relations))
    return GrantReport(role=role, tables=len(relations), restricted=restricted)


async def grant_ingestion(engine: AsyncEngine, role: str, *, runtime_role: str) -> GrantReport:
    """Reset the ingestion role's privileges to exactly :data:`INGESTION_PRIVILEGES` (ADR-033), in one
    transaction. Run after :func:`grant_runtime`, which revokes ``CONNECT`` from ``PUBLIC``."""
    if role == runtime_role:
        raise RuntimeRoleError(f"database role {role!r} is the runtime role; the ingestion role is separate")
    quoted = _quote(role)
    async with engine.begin() as connection:
        await _check_role(connection, role)
        relations = set((await connection.execute(text(_RELATIONS))).scalars())
        statements = await _reset(connection, quoted)
        granted = []
        for relation, privileges in INGESTION_PRIVILEGES.items():
            if relation in relations:
                granted.append(relation)
                statements.append(
                    f"GRANT {', '.join(privileges)} ON TABLE public.{_quote(relation)} TO {quoted}"
                )
        for statement in statements:
            await connection.execute(text(statement))
    return GrantReport(role=role, tables=len(granted), restricted=tuple(sorted(granted)))


@dataclass(frozen=True, slots=True)
class RoleStatus:
    """What the role of this connection could do to the audit log."""

    superuser: bool
    owns_audit_log: bool
    can_change_audit_log: bool
    can_read_users: bool = True  # the ingestion role must not (ADR-033)

    @property
    def separated(self) -> bool:
        return not (self.superuser or self.owns_audit_log or self.can_change_audit_log)

    @property
    def ingestion_only(self) -> bool:
        """The role of worker-ingestion: separated and without access to accounts (ADR-033)."""
        return self.separated and not self.can_read_users


async def inspect_role(engine: AsyncEngine) -> RoleStatus | None:
    """``None`` before the first migration (no ``audit_logs`` table yet)."""
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT r.rolsuper, pg_has_role(c.relowner, 'USAGE'), "
                    "has_table_privilege(c.oid, 'UPDATE') OR has_table_privilege(c.oid, 'DELETE') "
                    "OR has_table_privilege(c.oid, 'TRUNCATE'), "
                    "coalesce(has_table_privilege(to_regclass('public.users'), 'SELECT'), false) "
                    "FROM pg_roles r CROSS JOIN pg_class c "
                    "WHERE r.rolname = current_user AND c.oid = to_regclass('public.audit_logs')"
                )
            )
        ).first()
    if row is None:
        return None
    return RoleStatus(
        superuser=bool(row[0]),
        owns_audit_log=bool(row[1]),
        can_change_audit_log=bool(row[2]),
        can_read_users=bool(row[3]),
    )

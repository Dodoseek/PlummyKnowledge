"""Moving knowledge bases to another embedding profile (ADR-042).

Vectors of the target profile are built next to the current ones while search keeps using the current profile;
then every knowledge base of the migration and their assistants switch in one transaction. Old vectors stay,
so going back is a migration like any other.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

MAX_MIGRATION_KNOWLEDGE_BASES: Final = 200


class EmbeddingMigrationStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class EmbeddingMigrationItem:
    knowledge_base_id: UUID
    previous_profile_id: UUID
    knowledge_base_name: str = ""  # for display, read with the migration


@dataclass(slots=True)
class EmbeddingMigration:
    id: UUID
    target_profile_id: UUID
    status: EmbeddingMigrationStatus
    items: tuple[EmbeddingMigrationItem, ...]
    requested_by: UUID | None
    created_at: datetime
    updated_at: datetime
    error_code: str | None = None
    finished_at: datetime | None = None

    @property
    def knowledge_base_ids(self) -> tuple[UUID, ...]:
        return tuple(sorted(item.knowledge_base_id for item in self.items))


@dataclass(frozen=True, slots=True)
class BlockedDocument:
    """A document whose vectors could not be built: the switch waits until its job is retried and succeeds
    or the document is deleted."""

    document_id: UUID
    filename: str
    job_id: UUID
    error_code: str | None


@dataclass(frozen=True, slots=True)
class MigrationProgress:
    """Live documents with an indexed version; ``ready`` ones have every vector of the target profile."""

    documents_total: int = 0
    documents_ready: int = 0
    documents_blocked: int = 0
    blocked: tuple[BlockedDocument, ...] = ()  # the first ones, for display


def embed_job_key(migration_id: UUID, version_id: UUID, job_id: UUID) -> str:
    """Idempotency key of an ``embed`` job; the prefix says which migration created it."""
    return f"{embed_job_prefix(migration_id)}{version_id.hex}:{job_id.hex}"


def embed_job_prefix(migration_id: UUID) -> str:
    return f"embed:{migration_id.hex}:"


def closed_group(selected: Collection[UUID], assistants: Iterable[Collection[UUID]]) -> set[UUID]:
    """The knowledge bases that must switch together with ``selected``: an assistant searches with one
    profile, so all its knowledge bases move at once, and so do those of any assistant they share."""
    group = set(selected)
    pending = [set(ids) for ids in assistants]
    changed = True
    while changed:
        changed = False
        for ids in pending:
            if ids & group and not ids <= group:
                group |= ids
                changed = True
    return group

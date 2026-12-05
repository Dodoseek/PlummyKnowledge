"""The protected in-app source viewer (API_CONTRACTS.md §2.11, SECURITY_MODEL.md §6.3).

Opening a citation is a new request for document text: access to a knowledge base of the document is checked
again every time; a citation in the history grants nothing. A deleted document, a chunk of another version
or document, and a missing grant all look the same (``404``), so the viewer reveals neither existence nor
content.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.documents.use_cases import DOCUMENT_NOT_FOUND, require_document_access
from plummy.application.errors import NotFoundError, OriginalNotViewableError
from plummy.application.ports import ChunkNeighbourhood, UnitOfWorkFactory
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.storage import StorageArea, StorageKey, StorageObjectNotFoundError, StorageProvider
from plummy.domain.audit import AuditAction
from plummy.domain.documents import Document, DocumentVersion, VersionStatus
from plummy.domain.knowledge import KbAccessLevel

CONTEXT_CHUNKS: Final = 2  # neighbours on each side of the cited chunk


@dataclass(frozen=True, slots=True)
class SourceView:
    document: Document
    version: DocumentVersion
    is_current: bool
    passage: ChunkNeighbourhood


class ViewSource:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, document_id: UUID, version_id: UUID, chunk_id: UUID
    ) -> SourceView:
        async with self._uow() as uow:
            document, _ = await require_document_access(
                uow, context, await uow.documents.get(document_id), KbAccessLevel.READ
            )
            version = await uow.documents.get_version(version_id)
            if version is None or version.document_id != document.id:
                raise NotFoundError(DOCUMENT_NOT_FOUND)
            passage = await uow.chunks.around(document.id, version.id, chunk_id, neighbours=CONTEXT_CHUNKS)
            if passage is None:
                raise NotFoundError(DOCUMENT_NOT_FOUND)
        return SourceView(document, version, document.current_version_id == version.id, passage)


PDF_MIME_TYPE: Final = "application/pdf"
# Versions whose original is kept in the documents area: the current one and those kept by retention.
_ORIGINAL_KEPT: Final = frozenset({VersionStatus.READY, VersionStatus.OUTDATED})


@dataclass(frozen=True, slots=True)
class OriginalFile:
    """The original PDF as a stream; the first chunk is already read, so a missing object is a ``404``."""

    filename: str
    size_bytes: int
    content: AsyncIterator[bytes]


def original_viewable(version: DocumentVersion) -> bool:
    return version.mime_type == PDF_MIME_TYPE and version.status in _ORIGINAL_KEPT


class OpenOriginalFile:
    """The original PDF of a version (ADR-032): the same access rule as the viewer, recorded in the audit log
    because the whole file leaves the system."""

    def __init__(self, uow: UnitOfWorkFactory, storage: StorageProvider) -> None:
        self._uow, self._storage = uow, storage

    async def execute(
        self, context: SecurityContext, client: ClientInfo, document_id: UUID, version_id: UUID
    ) -> OriginalFile:
        async with self._uow() as uow:
            document, _ = await require_document_access(
                uow, context, await uow.documents.get(document_id), KbAccessLevel.READ
            )
            version = await uow.documents.get_version(version_id)
            if version is None or version.document_id != document.id or version.status not in _ORIGINAL_KEPT:
                raise NotFoundError(DOCUMENT_NOT_FOUND)
            if version.mime_type != PDF_MIME_TYPE:
                raise OriginalNotViewableError("Only PDF originals can be opened.")
        stream = self._storage.open(StorageArea.DOCUMENTS, StorageKey(version.storage_key))
        try:
            first = await anext(stream, b"")
        except StorageObjectNotFoundError:
            raise NotFoundError(DOCUMENT_NOT_FOUND) from None
        async with self._uow() as uow:
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DOCUMENT_FILE_OPENED,
                    target_type="document",
                    target_id=document.id,
                    details={"version_id": str(version.id), "version_number": version.version_number},
                )
            )
            await uow.commit()
        return OriginalFile(document.filename, version.size_bytes, _prepend(first, stream))


async def _prepend(first: bytes, rest: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    try:
        if first:
            yield first
        async for chunk in rest:
            yield chunk
    finally:
        aclose = getattr(rest, "aclose", None)
        if aclose is not None:
            await aclose()

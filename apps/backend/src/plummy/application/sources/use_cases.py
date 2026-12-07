"""Data sources API use cases (API_CONTRACTS.md §2.9, ADR-020 §1, §6, §7).

Access: ``data_sources.read`` plus ``read`` on the source's knowledge base to see a source (otherwise ``404``,
its existence is not disclosed); ``data_sources.manage`` plus ``manage`` on that knowledge base to change it.
The ``upload`` source of a knowledge base is listed but lives and dies with it (ADR-008).

Tokens: the refresh token is stored only through the vault, encrypted; the access token lives in memory for
one call. Provider calls (token exchange, revoke) run outside database transactions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from plummy.application.audit import by_user
from plummy.application.auth.throttle import Limit
from plummy.application.errors import (
    ApplicationError,
    ConflictError,
    InvalidInputError,
    InvalidQueryParameterError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)
from plummy.application.knowledge.access import require_kb_access
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import (
    Clock,
    JobQueue,
    JobQueueUnavailableError,
    RateLimiter,
    RateLimiterUnavailableError,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.providers.use_cases import enforce_test_limit
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.sources.connection import (
    AccessTokens,
    ConnectorCallFailedError,
    ConnectorNotConfiguredError,
    SourceAuthRevokedError,
    SourceNotConnectedError,
    connector_failure,
    plausible_page_token,
    plausible_remote_id,
    provider_of,
)
from plummy.application.sources.jobs import (
    CANCELLED_BY_RECONFIGURATION,
    add_sync_job,
    first_mode,
    publish_sync,
)
from plummy.application.sources.oauth import (
    CODE_ATTEMPTS,
    STATE_TTL_SECONDS,
    code_challenge,
    device_id,
    new_code_verifier,
    new_state,
    plausible_state,
    state_key,
)
from plummy.application.sources.ports import (
    BrowsePage,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermissionDeniedError,
    OAuthClient,
    OAuthCodeRejectedError,
    OAuthStateStore,
    OAuthStateUnavailableError,
    PendingAuthorization,
    RemoteKind,
    SourceProviders,
)
from plummy.core.ids import new_id
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.documents import DeletionReason
from plummy.domain.identity import Permission
from plummy.domain.knowledge import (
    DataSource,
    DataSourceStatus,
    DataSourceType,
    InvalidKnowledgeInputError,
    KbAccessLevel,
    normalize_kb_name,
)
from plummy.domain.secrets import SecretKind, SecretValue
from plummy.domain.sources import (
    MANUAL_SYNCS_PER_HOUR,
    CredentialStatus,
    InvalidSyncIntervalError,
    SourceCredentials,
    SyncJob,
    SyncMode,
    SyncTrigger,
    check_sync_interval,
    default_sync_interval,
    next_sync_after,
    normalize_account_label,
)

logger = logging.getLogger(__name__)

SOURCE_NOT_FOUND: Final = "Data source not found."
CANCELLED_BY_SOURCE_DELETION: Final = "source_deleted"
CANCELLED_BY_DISCONNECT: Final = "source_disconnected"
MAX_CODE_LENGTH: Final = 2048
_FOLDER_KEYS: Final = frozenset({"folder_id", "folder_name", "drive_id"})


class _Unset:
    """Marks a PATCH field that was not sent (``None`` is a value: manual sync only)."""


UNSET: Final = _Unset()


class UploadSourceManagedByKnowledgeBaseError(ConflictError):
    """The upload source of a knowledge base is created, renamed and deleted with it."""

    code = "upload_source_managed_by_kb"


class OAuthStoreUnavailableError(ServiceUnavailableError):
    """The OAuth state store (Redis) is unavailable."""


class OAuthNotPendingError(ConflictError):
    """No connection of this source waits for a code in this session: not started, expired, used up or
    started elsewhere. Start connecting again."""

    code = "oauth_not_pending"


class OAuthCodeInvalidError(ApplicationError):
    """The provider refused the pasted code (mistyped, expired or used); ``attempts_left`` 0: start again."""

    code = "oauth_code_invalid"

    def __init__(self, attempts_left: int) -> None:
        super().__init__("The confirmation code is invalid or has expired.")
        self.attempts_left = attempts_left

    def extensions(self) -> dict[str, str]:
        return {"attempts_left": str(self.attempts_left)}


class OAuthConnectionFailedError(ConflictError):
    """The code was accepted, the connection was not: ``code`` is the reason of the callback (for example
    ``oauth_scope_missing`` or ``oauth_no_refresh_token``)."""

    def __init__(self, reason: str) -> None:
        super().__init__("The account was not connected.")
        self.code = reason


class OAuthCompletion(StrEnum):
    REDIRECT = "redirect"  # the provider sends the browser to our callback
    CODE = "code"  # the provider shows a code that the user pastes (ADR-040 §1a)


@dataclass(frozen=True, slots=True)
class OAuthStart:
    authorization_url: str
    completion: OAuthCompletion
    state: str | None  # only for ``code``: sent back with the code; bound to this session server-side


@dataclass(frozen=True, slots=True)
class DataSourceView:
    source: DataSource
    knowledge_base_id: UUID
    credentials: SourceCredentials | None


@dataclass(frozen=True, slots=True)
class DataSourceInput:
    type: DataSourceType
    name: str
    knowledge_base_id: UUID
    # Not sent: the default of the type (Yandex Disk syncs hourly, ADR-040 §5); ``None`` = manual sync only.
    sync_interval_minutes: int | _Unset | None = UNSET


@dataclass(frozen=True, slots=True)
class DataSourcePatch:
    name: str | None = None
    sync_interval_minutes: int | _Unset | None = UNSET  # ``None`` = manual sync only
    folder_id: str | _Unset | None = UNSET  # ``None`` = no folder (the source pauses)


@dataclass(frozen=True, slots=True)
class _Folder:
    id: str
    name: str
    drive_id: str | None


def _name(value: str) -> str:
    try:
        return normalize_kb_name(value)
    except InvalidKnowledgeInputError as exc:
        raise InvalidInputError(exc.field, exc.code, str(exc)) from None


def _interval(value: int | None) -> int | None:
    try:
        return check_sync_interval(value)
    except InvalidSyncIntervalError as exc:
        raise InvalidInputError("sync_interval_minutes", "invalid_sync_interval", str(exc)) from None


async def _visible(
    uow: UnitOfWork, context: SecurityContext, source_id: UUID, required: KbAccessLevel, *, lock: bool = False
) -> tuple[DataSource, UUID]:
    """The source and its knowledge base if the caller has ``required`` access to it."""
    source = await (uow.data_sources.get_for_update if lock else uow.data_sources.get)(source_id)
    kb_id = (await uow.data_sources.knowledge_base_of([source_id])).get(source_id) if source else None
    if source is None or source.deleted_at is not None or kb_id is None:
        raise NotFoundError(SOURCE_NOT_FOUND)
    try:
        await require_kb_access(uow, context, kb_id, required)
    except NotFoundError:
        raise NotFoundError(SOURCE_NOT_FOUND) from None
    except PermissionDeniedError:
        raise PermissionDeniedError("You do not have permission to manage this data source.") from None
    return source, kb_id


def _external(source: DataSource) -> None:
    if not source.is_external:
        raise UploadSourceManagedByKnowledgeBaseError()


async def _client(providers: SourceProviders, source_type: DataSourceType) -> OAuthClient:
    client = await providers.oauth(source_type)
    if client is None:
        raise ConnectorNotConfiguredError()
    return client


class ListDataSources:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, page: PageRequest, *, knowledge_base_id: UUID | None = None
    ) -> Page[DataSourceView]:
        context.require(Permission.DATA_SOURCES_READ)
        everything = context.has_permission(Permission.KNOWLEDGE_BASES_MANAGE)
        async with self._uow() as uow:
            sources = await uow.data_sources.page(
                page, visible_to=None if everything else context.user_id, knowledge_base_id=knowledge_base_id
            )
            ids = [source.id for source in sources.items]
            kbs = await uow.data_sources.knowledge_base_of(ids)
            views = [
                DataSourceView(source, kbs[source.id], await uow.source_credentials.get(source.id))
                for source in sources.items
                if source.id in kbs
            ]
        return Page(items=views, next_cursor=sources.next_cursor)


class GetDataSource:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, source_id: UUID) -> DataSourceView:
        context.require(Permission.DATA_SOURCES_READ)
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.READ)
            return DataSourceView(source, kb_id, await uow.source_credentials.get(source.id))


class CreateDataSource:
    """A new external source of one knowledge base, ``paused`` until connected and a folder is chosen."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock, providers: SourceProviders) -> None:
        self._uow, self._clock, self._providers = uow, clock, providers

    async def execute(
        self, context: SecurityContext, client: ClientInfo, data: DataSourceInput
    ) -> DataSourceView:
        context.require(Permission.DATA_SOURCES_MANAGE)
        if data.type is DataSourceType.UPLOAD:
            raise InvalidInputError(
                "type", "source_type_not_allowed", "Upload sources are created with their knowledge base."
            )
        name = _name(data.name)
        interval = _interval(
            default_sync_interval(data.type)
            if isinstance(data.sync_interval_minutes, _Unset)
            else data.sync_interval_minutes
        )
        if not await self._providers.configured(data.type):
            raise ConnectorNotConfiguredError()
        now = self._clock.now()
        async with self._uow() as uow:
            kb, _ = await require_kb_access(uow, context, data.knowledge_base_id, KbAccessLevel.MANAGE)
            source = DataSource(
                id=new_id(),
                type=data.type,
                name=name,
                status=DataSourceStatus.PAUSED,
                owner_knowledge_base_id=None,
                created_by=context.user_id,
                created_at=now,
                updated_at=now,
                sync_interval_minutes=interval,
            )
            await uow.data_sources.add(source)
            await uow.data_sources.attach(kb.id, source.id, at=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_CREATED,
                    target_type="data_source",
                    target_id=source.id,
                    details={"type": str(source.type), "knowledge_base_id": str(kb.id)},
                )
            )
            await uow.commit()
        return DataSourceView(source, kb.id, None)


class UpdateDataSource:
    """Name, schedule and the synced folder. A folder is checked at the provider (it exists, is a folder, is
    not in the trash) before it is saved; a source with valid credentials and a folder is ``active``."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        providers: SourceProviders,
        queue: JobQueue,
    ) -> None:
        self._uow, self._clock, self._providers = uow, clock, providers
        self._queue = queue
        self._tokens = AccessTokens(uow, clock, vault)

    async def execute(
        self, context: SecurityContext, client: ClientInfo, source_id: UUID, patch: DataSourcePatch
    ) -> DataSourceView:
        context.require(Permission.DATA_SOURCES_MANAGE)
        name = _name(patch.name) if patch.name is not None else None
        interval_changed = not isinstance(patch.sync_interval_minutes, _Unset)
        interval = (
            None
            if isinstance(patch.sync_interval_minutes, _Unset)
            else _interval(patch.sync_interval_minutes)
        )
        folder_changed = not isinstance(patch.folder_id, _Unset)
        folder_id = None if isinstance(patch.folder_id, _Unset) else patch.folder_id
        if folder_id is not None and not plausible_remote_id(folder_id):
            raise InvalidInputError("folder_id", "invalid_folder_id", "Not a valid folder identifier.")
        folder: _Folder | None = None
        async with self._uow() as uow:
            source, _ = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            _external(source)
        if folder_id is not None and folder_id != source.config.get("folder_id"):
            folder = await self._check_folder(source, folder_id)
        now = self._clock.now()
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.MANAGE, lock=True)
            _external(source)
            credentials = await uow.source_credentials.get(source.id)
            changed: list[str] = []
            job: SyncJob | None = None
            if name is not None and name != source.name:
                source.name = name
                changed.append("name")
            if interval_changed and interval != source.sync_interval_minutes:
                source.sync_interval_minutes = interval
                source.next_sync_at = (
                    next_sync_after(source.last_sync_at, interval)
                    if source.last_sync_at is not None
                    else None
                )
                changed.append("sync_interval_minutes")
            if folder_changed and (folder.id if folder else folder_id) != source.config.get("folder_id"):
                self._set_folder(source, folder, credentials)
                changed.append("folder_id")
                # The running sync belongs to the old folder; the new one is listed from scratch.
                await uow.sync_jobs.cancel_active(source.id, error_code=CANCELLED_BY_RECONFIGURATION, at=now)
                if source.status is DataSourceStatus.ACTIVE:
                    job = await add_sync_job(
                        uow,
                        source,
                        trigger=SyncTrigger.INITIAL,
                        mode=SyncMode.INITIAL,
                        requested_by=context.user_id,
                        now=now,
                    )
            if changed:
                await uow.data_sources.save(source, at=now)
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.DATA_SOURCE_UPDATED,
                        target_type="data_source",
                        target_id=source.id,
                        details={"fields": ",".join(changed)},
                    )
                )
            await uow.commit()
        if job is not None:
            await publish_sync(self._uow, self._queue, job.id)
        return DataSourceView(source, kb_id, credentials)

    async def _check_folder(self, source: DataSource, folder_id: str) -> _Folder:
        oauth, connector = await provider_of(self._providers, source)
        try:
            token = await self._tokens.get(oauth, source.id)
            item = await connector.get_item(token, folder_id)
        except (ConnectorNotFoundError, ConnectorPermissionDeniedError):
            raise InvalidInputError("folder_id", "folder_not_found", "The folder was not found.") from None
        except ConnectorError as exc:
            raise connector_failure(exc) from None
        if item.kind is not RemoteKind.FOLDER or item.trashed:
            raise InvalidInputError(
                "folder_id", "not_a_folder", "The item is not a folder or is in the trash."
            )
        return _Folder(item.id, item.name, item.drive_id)

    @staticmethod
    def _set_folder(
        source: DataSource, folder: _Folder | None, credentials: SourceCredentials | None
    ) -> None:
        """Another folder is another scope: the next sync lists it in full (and reconciles the documents)."""
        config = {key: value for key, value in source.config.items() if key not in _FOLDER_KEYS}
        if folder is not None:
            config.update(folder_id=folder.id, folder_name=folder.name)
            if folder.drive_id is not None:
                config["drive_id"] = folder.drive_id
        source.config = config
        source.sync_cursor = None
        revoked = credentials is not None and credentials.status is CredentialStatus.REVOKED
        if source.status is not DataSourceStatus.DISCONNECTED and not revoked:
            connected = credentials is not None and credentials.status is CredentialStatus.VALID
            source.status = (
                DataSourceStatus.ACTIVE if folder is not None and connected else DataSourceStatus.PAUSED
            )
            if connected:
                source.last_error = None


async def drop_credentials(
    uow: UnitOfWork, vault: SecretVault, source_id: UUID
) -> tuple[SourceCredentials | None, SecretValue | None]:
    """Deletes the credentials and their secret in the caller's transaction; the token, to revoke after the
    commit (``None`` when it cannot be decrypted any more)."""
    credentials = await uow.source_credentials.get(source_id)
    if credentials is None:
        return None, None
    token: SecretValue | None = None
    try:
        token = await vault.reveal(uow, credentials.secret_ref_id)
    except ServiceUnavailableError:
        logger.warning("refresh token not readable, revoke skipped", extra={"data_source_id": str(source_id)})
    await uow.source_credentials.delete(source_id)
    await uow.secrets.delete(credentials.secret_ref_id)
    return credentials, token


async def revoke_token(client: OAuthClient | None, token: SecretValue | None, source_id: UUID) -> bool:
    """Best effort: a provider failure never blocks the local removal (ADR-020 §7)."""
    if client is None or token is None:
        return False
    try:
        return await client.revoke(token)
    except ConnectorError as exc:
        logger.warning(
            "token revocation failed", extra={"data_source_id": str(source_id), "error_code": exc.code}
        )
        return False


class DisconnectDataSource:
    """Revoke at the provider, delete the credentials, stop syncing; documents stay until the source is
    deleted."""

    def __init__(
        self, uow: UnitOfWorkFactory, clock: Clock, vault: SecretVault, providers: SourceProviders
    ) -> None:
        self._uow, self._clock, self._vault, self._providers = uow, clock, vault, providers

    async def execute(self, context: SecurityContext, client: ClientInfo, source_id: UUID) -> DataSourceView:
        context.require(Permission.DATA_SOURCES_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.MANAGE, lock=True)
            _external(source)
            disconnection = await disconnect_source_in(uow, self._vault, source, now=now)
            await uow.commit()
        revoked = await revoke_token(await self._providers.oauth(source.type), disconnection.token, source.id)
        async with self._uow() as uow:
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_DISCONNECTED,
                    target_type="data_source",
                    target_id=source.id,
                    details={
                        "had_credentials": disconnection.had_credentials,
                        "revoked_at_provider": revoked,
                        "sync_jobs_cancelled": disconnection.sync_jobs_cancelled,
                    },
                )
            )
            await uow.commit()
        return DataSourceView(source, kb_id, None)


class DeleteDataSource:
    """Disconnect, then every document of the source is deleted (``source_deleted``) and purged later."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        queue: JobQueue,
        clock: Clock,
        vault: SecretVault,
        providers: SourceProviders,
    ) -> None:
        self._uow, self._queue, self._clock, self._vault, self._providers = (
            uow,
            queue,
            clock,
            vault,
            providers,
        )

    async def execute(self, context: SecurityContext, client: ClientInfo, source_id: UUID) -> int:
        context.require(Permission.DATA_SOURCES_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.MANAGE, lock=True)
            _external(source)
            deletion = await delete_source_in(uow, self._vault, source, now=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_DELETED,
                    target_type="data_source",
                    target_id=source.id,
                    details={
                        "knowledge_base_id": str(kb_id),
                        "documents": len(deletion.documents),
                        "jobs_cancelled": deletion.jobs_cancelled,
                    },
                )
            )
            await uow.commit()
        await finish_source_deletion(deletion, self._queue, self._providers, source)
        return len(deletion.documents)


@dataclass(frozen=True, slots=True)
class Disconnection:
    had_credentials: bool
    token: SecretValue | None  # to revoke at the provider after the commit
    sync_jobs_cancelled: int


async def disconnect_source_in(
    uow: UnitOfWork, vault: SecretVault, source: DataSource, *, now: datetime
) -> Disconnection:
    """Inside the caller's transaction, on a locked external source: credentials deleted, sync stopped.
    Shared by the API and ``maintenance reapply-deletions`` (ADR-023 §6)."""
    credentials, token = await drop_credentials(uow, vault, source.id)
    cancelled = await uow.sync_jobs.cancel_active(source.id, error_code=CANCELLED_BY_DISCONNECT, at=now)
    source.status = DataSourceStatus.DISCONNECTED
    source.next_sync_at = None
    source.sync_cursor = None
    await uow.data_sources.save(source, at=now)
    return Disconnection(credentials is not None, token, cancelled)


@dataclass(frozen=True, slots=True)
class SourceDeletion:
    token: SecretValue | None
    documents: list[UUID]
    jobs_cancelled: int


async def delete_source_in(
    uow: UnitOfWork, vault: SecretVault, source: DataSource, *, now: datetime
) -> SourceDeletion:
    """Inside the caller's transaction, on a locked external source: credentials, sync jobs, documents
    (``source_deleted``) and the source itself. Shared by the API and ``maintenance reapply-deletions``."""
    _, token = await drop_credentials(uow, vault, source.id)
    await uow.sync_jobs.cancel_active(source.id, error_code=CANCELLED_BY_SOURCE_DELETION, at=now)
    documents = await uow.documents.mark_deleted_in_source(source.id, DeletionReason.SOURCE_DELETED, at=now)
    cancelled = await uow.ingestion_jobs.cancel_unfinished(documents, CANCELLED_BY_SOURCE_DELETION, at=now)
    await uow.data_sources.detach(source.id)
    await uow.data_sources.mark_deleted(source.id, at=now)
    return SourceDeletion(token, documents, cancelled)


async def finish_source_deletion(
    deletion: SourceDeletion, queue: JobQueue, providers: SourceProviders, source: DataSource
) -> None:
    """After the commit: revoke the token at the provider and publish the purges."""
    await revoke_token(await providers.oauth(source.type), deletion.token, source.id)
    for document_id in deletion.documents:
        try:
            await queue.enqueue_purge(document_id)
        except JobQueueUnavailableError:
            logger.warning(
                "purge not published, broker unavailable", extra={"data_source_id": str(source.id)}
            )
            break  # the sweep purges the rest


class StartOAuth:
    """``state`` (single use, bound to the session and the user, 10 minutes) and a PKCE verifier are kept
    server-side; the browser only gets the provider's authorization URL."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        states: OAuthStateStore,
        providers: SourceProviders,
        redirect_uri: str | None,
        clock: Clock,
    ) -> None:
        self._uow, self._states, self._providers, self._redirect_uri = uow, states, providers, redirect_uri
        self._clock = clock

    async def execute(self, context: SecurityContext, client: ClientInfo, source_id: UUID) -> OAuthStart:
        context.require(Permission.DATA_SOURCES_MANAGE)
        async with self._uow() as uow:
            source, _ = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            _external(source)
            oauth = await _client(self._providers, source.type)
            by_code = oauth.code_redirect_uri is not None
            redirect_uri = oauth.code_redirect_uri or self._redirect_uri
            if redirect_uri is None:
                raise ConnectorNotConfiguredError()
            state, verifier = new_state(), new_code_verifier()
            try:
                await self._states.put(
                    state_key(state),
                    PendingAuthorization(
                        data_source_id=source.id,
                        user_id=context.user_id,
                        session_id=context.session_id,
                        code_verifier=verifier,
                        attempts_left=CODE_ATTEMPTS if by_code else 1,
                        expires_at=(
                            self._clock.now() + timedelta(seconds=STATE_TTL_SECONDS) if by_code else None
                        ),
                    ),
                    ttl_seconds=STATE_TTL_SECONDS,
                )
            except OAuthStateUnavailableError:
                raise OAuthStoreUnavailableError() from None
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_OAUTH_STARTED,
                    target_type="data_source",
                    target_id=source.id,
                )
            )
            await uow.commit()
        url = oauth.authorization_url(
            state=state,
            code_challenge=code_challenge(verifier),
            redirect_uri=redirect_uri,
            device_id=device_id(verifier),
        )
        if by_code:
            return OAuthStart(url, OAuthCompletion.CODE, state)
        return OAuthStart(url, OAuthCompletion.REDIRECT, None)


@dataclass(frozen=True, slots=True)
class CallbackParams:
    state: str | None
    code: str | None
    error: str | None


class _OAuthFailedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _ui_path(kb_id: UUID | None, source_id: UUID | None, outcome: str, reason: str | None = None) -> str:
    """Built only from server-side values: the callback is not an open redirect."""
    if kb_id is None or source_id is None:
        path = "/knowledge-bases?oauth=" + outcome
    else:
        path = f"/knowledge-bases/{kb_id}?source={source_id}&oauth={outcome}"
    return path + (f"&reason={reason}" if reason else "")


class CompleteOAuth:
    """``GET /data-sources/oauth/callback``. Every failure ends in a redirect to the UI with a reason code and
    an audit entry; the provider's own error text is never shown or stored."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        states: OAuthStateStore,
        providers: SourceProviders,
        redirect_uri: str | None,
        queue: JobQueue,
    ) -> None:
        self._uow, self._clock, self._vault = uow, clock, vault
        self._states, self._providers, self._redirect_uri = states, providers, redirect_uri
        self._queue = queue

    async def execute(
        self, context: SecurityContext | None, client: ClientInfo, params: CallbackParams
    ) -> str:
        if not plausible_state(params.state):
            return _ui_path(None, None, "failed", "oauth_state_invalid")
        assert params.state is not None  # noqa: S101 - checked by plausible_state
        try:
            pending = await self._states.take(state_key(params.state))
        except OAuthStateUnavailableError:
            return _ui_path(None, None, "failed", "oauth_unavailable")
        if pending is None or pending.expires_at is not None:  # a code start never ends here (ADR-040 §1a)
            return _ui_path(None, None, "failed", "oauth_state_invalid")
        kb_id: UUID | None = None
        try:
            if (
                context is None
                or context.session_id != pending.session_id
                or context.user_id != pending.user_id
            ):
                raise _OAuthFailedError("oauth_session_mismatch")
            kb_id = await self._authorize(context, pending.data_source_id)
            if params.error is not None:
                raise _OAuthFailedError(
                    "oauth_denied" if params.error == "access_denied" else "oauth_provider_error"
                )
            if not params.code or len(params.code) > MAX_CODE_LENGTH:
                raise _OAuthFailedError("oauth_code_missing")
            await self._connect(context, client, pending, SecretValue(params.code))
        except _OAuthFailedError as failure:
            await self._record_failure(context, client, pending, failure.reason)
            return _ui_path(kb_id, pending.data_source_id if kb_id else None, "failed", failure.reason)
        return _ui_path(kb_id, pending.data_source_id, "connected")

    async def submit_code(
        self, context: SecurityContext, client: ClientInfo, source_id: UUID, state: str, code: str
    ) -> DataSourceView:
        """``POST /data-sources/{id}/oauth/code`` (ADR-040 §1a): the code the provider showed to the user. The
        pending start must be of this source, this session and this user; a refused code may be entered again
        :data:`CODE_ATTEMPTS` times within the 10 minutes of the start."""
        context.require(Permission.DATA_SOURCES_MANAGE)
        if not plausible_state(state):
            raise OAuthNotPendingError()
        try:
            pending = await self._states.take(state_key(state))
        except OAuthStateUnavailableError:
            raise OAuthStoreUnavailableError() from None
        if pending is None or pending.expires_at is None:  # a redirect start waits for the callback
            raise OAuthNotPendingError()
        if (
            pending.data_source_id != source_id
            or pending.session_id != context.session_id
            or pending.user_id != context.user_id
        ):
            await self._record_failure(context, client, pending, "oauth_session_mismatch")
            raise OAuthNotPendingError()
        typed = code.strip()
        try:
            await self._authorize(context, source_id)
            if not typed or len(typed) > MAX_CODE_LENGTH:
                raise _OAuthFailedError("oauth_code_invalid")
            await self._connect(context, client, pending, SecretValue(typed))
        except _OAuthFailedError as failure:
            await self._record_failure(context, client, pending, failure.reason)
            if failure.reason == "oauth_code_invalid":
                raise OAuthCodeInvalidError(await self._keep_for_retry(state, pending)) from None
            if failure.reason == "oauth_forbidden":
                raise PermissionDeniedError(
                    "You do not have permission to manage this data source."
                ) from None
            raise OAuthConnectionFailedError(failure.reason) from None
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.READ)
            return DataSourceView(source, kb_id, await uow.source_credentials.get(source.id))

    async def _keep_for_retry(self, state: str, pending: PendingAuthorization) -> int:
        """Puts the start back with one try less, until its original end; returns the tries left."""
        assert pending.expires_at is not None  # noqa: S101 - a code start
        left = pending.attempts_left - 1
        remaining = int((pending.expires_at - self._clock.now()).total_seconds())
        if left <= 0 or remaining <= 0:
            return 0
        try:
            await self._states.put(
                state_key(state),
                PendingAuthorization(
                    data_source_id=pending.data_source_id,
                    user_id=pending.user_id,
                    session_id=pending.session_id,
                    code_verifier=pending.code_verifier,
                    attempts_left=left,
                    expires_at=pending.expires_at,
                ),
                ttl_seconds=remaining,
            )
        except OAuthStateUnavailableError:
            return 0
        return left

    async def _authorize(self, context: SecurityContext, source_id: UUID) -> UUID:
        """The user must still be allowed to manage the source: rights may have changed since the start."""
        if not context.has_permission(Permission.DATA_SOURCES_MANAGE):
            raise _OAuthFailedError("oauth_forbidden")
        async with self._uow() as uow:
            try:
                source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            except (NotFoundError, PermissionDeniedError):
                raise _OAuthFailedError("oauth_forbidden") from None
            if not source.is_external:
                raise _OAuthFailedError("oauth_forbidden")
        return kb_id

    async def _connect(
        self, context: SecurityContext, client: ClientInfo, pending: PendingAuthorization, code: SecretValue
    ) -> None:
        async with self._uow() as uow:
            source = await uow.data_sources.get(pending.data_source_id)
        assert source is not None  # noqa: S101 - checked by _authorize
        oauth = await self._providers.oauth(source.type)
        redirect_uri = oauth.code_redirect_uri or self._redirect_uri if oauth is not None else None
        if oauth is None or redirect_uri is None:
            raise _OAuthFailedError("oauth_not_configured")
        try:
            grant = await oauth.exchange_code(
                code,
                code_verifier=SecretValue(pending.code_verifier),
                redirect_uri=redirect_uri,
                device_id=device_id(pending.code_verifier),
            )
        except OAuthCodeRejectedError as exc:
            raise _OAuthFailedError("oauth_code_invalid") from exc
        except ConnectorError as exc:
            raise _OAuthFailedError("oauth_exchange_failed") from exc
        if grant.refresh_token is None:
            await revoke_token(oauth, grant.access_token, source.id)
            raise _OAuthFailedError("oauth_no_refresh_token")
        if not oauth.has_required_scopes(grant.granted_scopes):
            await revoke_token(oauth, grant.refresh_token, source.id)
            raise _OAuthFailedError("oauth_scope_missing")
        try:
            label = normalize_account_label(await oauth.account_label(grant.access_token))
        except ConnectorError:
            label = None  # the label is for display only

        now = self._clock.now()
        previous: SecretValue | None = None
        async with self._uow() as uow:
            source = await uow.data_sources.get_for_update(pending.data_source_id)
            if source is None or source.deleted_at is not None:
                await revoke_token(oauth, grant.refresh_token, pending.data_source_id)
                raise _OAuthFailedError("oauth_forbidden")
            existing = await uow.source_credentials.get(source.id)
            if existing is not None:
                try:
                    previous = await self._vault.reveal(uow, existing.secret_ref_id)
                except ServiceUnavailableError:
                    previous = None
                record = await self._vault.replace(uow, existing.secret_ref_id, grant.refresh_token)
            else:
                record = await self._vault.store(uow, SecretKind.OAUTH_REFRESH_TOKEN, grant.refresh_token)
            credentials = SourceCredentials(
                data_source_id=source.id,
                secret_ref_id=record.id,
                account_label=label,
                granted_scopes=tuple(sorted(set(grant.granted_scopes))),
                status=CredentialStatus.VALID,
                created_at=existing.created_at if existing else now,
                updated_at=now,
                connected_by=context.user_id,
                last_refreshed_at=now,
            )
            if existing is None:
                await uow.source_credentials.add(credentials)
            else:
                await uow.source_credentials.save(credentials)
            source.status = (
                DataSourceStatus.ACTIVE if source.config.get("folder_id") else DataSourceStatus.PAUSED
            )
            source.last_error = None
            job = None
            if source.status is DataSourceStatus.ACTIVE:
                trigger = SyncTrigger.INITIAL if source.sync_cursor is None else SyncTrigger.MANUAL
                job = await add_sync_job(
                    uow,
                    source,
                    trigger=trigger,
                    mode=first_mode(source),
                    requested_by=context.user_id,
                    now=now,
                )
            await uow.data_sources.save(source, at=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_CONNECTED,
                    target_type="data_source",
                    target_id=source.id,
                    details={
                        "scopes": " ".join(credentials.granted_scopes),
                        "reconnected": existing is not None,
                    },
                )
            )
            await uow.commit()
        if previous is not None and previous.reveal() != grant.refresh_token.reveal():
            await revoke_token(oauth, previous, source.id)
        if job is not None:
            await publish_sync(self._uow, self._queue, job.id)

    async def _record_failure(
        self,
        context: SecurityContext | None,
        client: ClientInfo,
        pending: PendingAuthorization,
        reason: str,
    ) -> None:
        async with self._uow() as uow:
            if context is not None:
                entry = by_user(
                    context,
                    client,
                    AuditAction.DATA_SOURCE_OAUTH_FAILED,
                    target_type="data_source",
                    target_id=pending.data_source_id,
                    details={"reason": reason},
                    outcome=AuditOutcome.DENIED
                    if reason == "oauth_session_mismatch"
                    else AuditOutcome.FAILURE,
                )
            else:
                entry = AuditEntry(
                    action=AuditAction.DATA_SOURCE_OAUTH_FAILED,
                    outcome=AuditOutcome.DENIED,
                    actor_type=ActorType.ANONYMOUS,
                    target_type="data_source",
                    target_id=pending.data_source_id,
                    ip_address=client.ip_address,
                    user_agent=client.user_agent,
                    details={"reason": reason},
                )
            await uow.audit.record(entry)
            await uow.commit()


class SyncInProgressError(ConflictError):
    """The source already has a queued or running sync job."""

    code = "sync_in_progress"


class SourceNotActiveError(ConflictError):
    """The source cannot sync now: no folder chosen, paused or disconnected."""

    code = "source_not_active"


class RequestSync:
    """``POST /data-sources/{id}/sync``: ``data_sources.sync`` and ``manage`` on the knowledge base; at most
    :data:`MANUAL_SYNCS_PER_HOUR` per source. Without a saved cursor the sync is a full listing."""

    def __init__(self, uow: UnitOfWorkFactory, queue: JobQueue, limiter: RateLimiter, clock: Clock) -> None:
        self._uow, self._queue, self._limiter, self._clock = uow, queue, limiter, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, source_id: UUID, mode: SyncMode
    ) -> SyncJob:
        context.require(Permission.DATA_SOURCES_SYNC)
        if mode is SyncMode.INITIAL:
            raise InvalidInputError("mode", "invalid_mode", "The mode must be incremental or reconciliation.")
        async with self._uow() as uow:
            source, _ = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            _external(source)
            await self._check_ready(uow, source)
            if await uow.sync_jobs.active_for_source(source.id) is not None:
                raise SyncInProgressError("A sync of this source is already queued or running.")
        await self._enforce_rate_limit(source_id)
        now = self._clock.now()
        async with self._uow() as uow:
            source, kb_id = await _visible(uow, context, source_id, KbAccessLevel.MANAGE, lock=True)
            await self._check_ready(uow, source)
            trigger = SyncTrigger.RECONCILIATION if mode is SyncMode.RECONCILIATION else SyncTrigger.MANUAL
            job = await add_sync_job(
                uow, source, trigger=trigger, mode=mode, requested_by=context.user_id, now=now
            )
            if job is None:
                raise SyncInProgressError("A sync of this source is already queued or running.")
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.SYNC_REQUESTED,
                    target_type="data_source",
                    target_id=source.id,
                    details={
                        "sync_job_id": str(job.id),
                        "mode": str(job.mode),
                        "knowledge_base_id": str(kb_id),
                    },
                )
            )
            await uow.commit()
        await publish_sync(self._uow, self._queue, job.id)  # the scheduler sends it later if this fails
        return job

    @staticmethod
    async def _check_ready(uow: UnitOfWork, source: DataSource) -> None:
        credentials = await uow.source_credentials.get(source.id)
        if credentials is not None and credentials.status is CredentialStatus.REVOKED:
            raise SourceAuthRevokedError()
        if credentials is None or credentials.status is not CredentialStatus.VALID:
            raise SourceNotConnectedError()
        if source.status is not DataSourceStatus.ACTIVE:
            raise SourceNotActiveError("Choose a folder before syncing this source.")

    async def _enforce_rate_limit(self, source_id: UUID) -> None:
        limit = Limit(f"sync:source:{source_id.hex}:1h", MANUAL_SYNCS_PER_HOUR, 60 * 60)
        try:
            status = await self._limiter.hit(
                limit.name, limit=limit.limit, window_seconds=limit.window_seconds
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None
        if not status.allowed:
            raise RateLimitedError(status.retry_after_seconds)


# --- working with the provider ---------------------------------------------------------------------------


class BrowseDataSource:
    """The folder picker (ADR-020 §6): folders under ``parent_id`` at the provider, read with a fresh access
    token. Picking a folder does not narrow what the token can read; the UI says so."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        providers: SourceProviders,
    ) -> None:
        self._uow, self._providers = uow, providers
        self._tokens = AccessTokens(uow, clock, vault)

    async def execute(
        self, context: SecurityContext, source_id: UUID, parent_id: str | None, cursor: str | None
    ) -> BrowsePage:
        context.require(Permission.DATA_SOURCES_MANAGE)
        if parent_id is not None and not plausible_remote_id(parent_id):
            raise InvalidQueryParameterError(
                "parent_id", "invalid_folder_id", "Not a valid folder identifier."
            )
        if cursor is not None and not plausible_page_token(cursor):
            raise InvalidQueryParameterError("cursor", "invalid_cursor", "Not a valid cursor.")
        async with self._uow() as uow:
            source, _ = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            _external(source)
        oauth, connector = await provider_of(self._providers, source)
        try:
            token = await self._tokens.get(oauth, source.id)
            return await connector.browse(token, parent_id, page_token=cursor)
        except (ConnectorNotFoundError, ConnectorPermissionDeniedError):
            if parent_id is None:
                raise ConnectorCallFailedError(ConnectorPermissionDeniedError()) from None
            raise InvalidQueryParameterError(
                "parent_id", "folder_not_found", "The folder was not found."
            ) from None
        except ConnectorError as exc:
            raise connector_failure(exc) from None


class ValidationStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ValidationReport:
    status: ValidationStatus
    checked_at: datetime
    error_code: str | None = None
    account_label: str | None = None
    folder_accessible: bool | None = None  # ``None`` without a chosen folder


class ValidateDataSource:
    """``validate_connection`` (§7): refreshes the token, reads the account and checks the chosen folder.
    Provider failures are reported, not raised; ``provider_test`` rate limit."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        vault: SecretVault,
        providers: SourceProviders,
        limiter: RateLimiter,
    ) -> None:
        self._uow, self._clock, self._providers = uow, clock, providers
        self._limiter = limiter
        self._tokens = AccessTokens(uow, clock, vault)

    async def execute(self, context: SecurityContext, source_id: UUID) -> ValidationReport:
        context.require(Permission.DATA_SOURCES_MANAGE)
        async with self._uow() as uow:
            source, _ = await _visible(uow, context, source_id, KbAccessLevel.MANAGE)
            _external(source)
        oauth, connector = await provider_of(self._providers, source)
        await enforce_test_limit(self._limiter)
        folder_id = source.config.get("folder_id")
        label: str | None = None
        accessible: bool | None = None
        try:
            token = await self._tokens.get(oauth, source.id)
            label = normalize_account_label(await oauth.account_label(token))
            if folder_id is not None:
                try:
                    item = await connector.get_item(token, folder_id)
                    accessible = item.kind is RemoteKind.FOLDER and not item.trashed
                except (ConnectorNotFoundError, ConnectorPermissionDeniedError):
                    accessible = False
        except ConnectorError as exc:
            return ValidationReport(ValidationStatus.FAILED, self._clock.now(), error_code=exc.code)
        await self._update_label(source.id, label)
        failed = accessible is False
        return ValidationReport(
            ValidationStatus.FAILED if failed else ValidationStatus.OK,
            self._clock.now(),
            error_code="folder_not_found" if failed else None,
            account_label=label,
            folder_accessible=accessible,
        )

    async def _update_label(self, source_id: UUID, label: str | None) -> None:
        if label is None:
            return
        async with self._uow() as uow:
            credentials = await uow.source_credentials.get(source_id)
            if credentials is not None and credentials.account_label != label:
                credentials.account_label = label
                credentials.updated_at = self._clock.now()
                await uow.source_credentials.save(credentials)
                await uow.commit()

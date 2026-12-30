"""Ports (interfaces) implemented by infrastructure adapters (ARCHITECTURE.md §5)."""

from __future__ import annotations

import enum
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING, Any, Final, Protocol, Self
from uuid import UUID

from plummy.application.ingestion.chunking import ChunkDraft
from plummy.application.pagination import Page, PageRequest
from plummy.application.retrieval.model import ChunkHit, RetrievalScope
from plummy.application.usage.ports import UsageRepository
from plummy.domain.ai import AIProvider, EmbeddingProfile, ModelConfig, ProviderType, TestStatus
from plummy.domain.assistants import Assistant
from plummy.domain.audit import AuditEntry, AuditEvent, AuditRecord
from plummy.domain.chat import Conversation, GenerationRun, Message, MessageCitation, MessageStatus
from plummy.domain.documents import (
    DeletionReason,
    Document,
    DocumentStatus,
    DocumentVersion,
    IngestionJob,
    JobStatus,
)
from plummy.domain.embedding_migrations import EmbeddingMigration, EmbeddingMigrationStatus, MigrationProgress
from plummy.domain.identity import (
    AuthMethod,
    Group,
    InstanceState,
    SessionRevokeReason,
    User,
    UserIdentity,
    UserSession,
    UserStatus,
)
from plummy.domain.knowledge import DataSource, DataSourceType, KbAccessLevel, KbGrant, KnowledgeBase
from plummy.domain.local_models import InstallationStatus, InstallStage, LocalModel, ModelUsage
from plummy.domain.mail import MailSecurity, MailSettings, MailSettingsSource, MailTemplate
from plummy.domain.secrets import SecretKind, SecretValue
from plummy.domain.sources import ConnectorSettings, SourceCredentials, SyncJob

if TYPE_CHECKING:
    from plummy.application.notifications import NotificationRepository
    from plummy.application.usage.limits import UsageLimitRepository


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time, timezone-aware UTC."""
        ...


class PasswordHasher(Protocol):
    async def hash(self, password: str) -> str: ...

    async def verify(self, password_hash: str | None, password: str) -> bool:
        """``False`` for a mismatch. With ``None`` it still does the same amount of work (timing safety)."""
        ...

    def needs_rehash(self, password_hash: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class IdentityClaims:
    """The verified claims of an ID token (ADR-026 §3); nothing here is a token or a secret."""

    issuer: str
    subject: str
    email: str | None
    email_verified: bool
    name: str | None


class IdentityProviderError(Exception):
    """Sign-in through the identity provider failed. ``str()`` is a fixed reason, never provider text."""


class IdentityProviderUnavailableError(IdentityProviderError):
    """Discovery, keys or the token endpoint could not be reached or answered unusably."""


class IdentityExchangeRejectedError(IdentityProviderError):
    """The token endpoint refused the authorization code (expired, used, wrong verifier or client)."""


class IdentityTokenInvalidError(IdentityProviderError):
    """The ID token failed verification: signature, algorithm, issuer, audience, lifetime or nonce."""


class IdentityProvider(Protocol):
    """The organization's OpenID Connect provider (ADR-026): Authorization Code with PKCE."""

    async def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str, redirect_uri: str
    ) -> str: ...

    async def authenticate(
        self, code: SecretValue, *, code_verifier: SecretValue, nonce: str, redirect_uri: str
    ) -> IdentityClaims:
        """Exchanges the code and verifies the ID token. Provider tokens are discarded, never returned."""
        ...


@dataclass(frozen=True, slots=True)
class PendingSignIn:
    """Server-side state of one sign-in through the identity provider, keyed by SHA-256 of ``state``
    (ADR-026 §2). ``binding_hash`` is SHA-256 (hex) of the browser's binding cookie."""

    nonce: str
    code_verifier: str
    return_path: str
    binding_hash: str
    created_at: datetime


class SignInStateUnavailableError(Exception):
    """The sign-in state store (Redis) is unavailable."""


class SignInStateStore(Protocol):
    async def put(self, key: str, pending: PendingSignIn, *, ttl_seconds: int) -> None: ...

    async def take(self, key: str) -> PendingSignIn | None:
        """Returns and deletes the entry in one step: a ``state`` is usable once."""
        ...


@dataclass(frozen=True, slots=True)
class RateLimitStatus:
    allowed: bool
    retry_after_seconds: int


class UniqueViolationError(Exception):
    """A concurrent transaction inserted the same unique value first (email, group name)."""


class RateLimiterUnavailableError(Exception):
    """The counter store is unreachable; callers fail closed."""


class GenerationControlUnavailableError(Exception):
    """The coordination store is unreachable; no generation starts without its limits (ADR-019 §2)."""


class ChatEventLogUnavailableError(Exception):
    """The store of a generation's events is unreachable (ADR-039)."""


@dataclass(frozen=True, slots=True)
class LoggedChatEvent:
    """One event of a generation as the stream sends it: its position, SSE event name and data."""

    id: str
    name: str
    data: dict[str, Any]


class ChatEventLog(Protocol):
    """The events of each generation, shared by every API process (ADR-039 §1): the generation appends them
    in the background, any number of readers follow them from the start or after a position. Holds the text
    of the answer: kept only while the generation runs and a short while after."""

    async def append(self, run_id: UUID, name: str, data: dict[str, Any]) -> str:
        """Adds an event; returns its position."""
        ...

    async def finish(self, run_id: UUID, *, ttl_seconds: int) -> None:
        """Marks the end of the events (readers stop there) and lets them expire after ``ttl_seconds``."""
        ...

    async def read(self, run_id: UUID, *, after: str, block_ms: int) -> list[LoggedChatEvent]:
        """Events after the position ``after`` (``"0"``: from the start), waiting up to ``block_ms`` for the
        first one; the end mark comes back as an event named :data:`END_OF_EVENTS`."""
        ...

    async def exists(self, run_id: UUID) -> bool: ...


END_OF_EVENTS: Final = "end"


class SlotOutcome(enum.Enum):
    TAKEN = "taken"
    USER_BUSY = "user_busy"  # the user already runs ``limit`` generations
    INSTANCE_BUSY = "instance_busy"  # the installation already runs ``instance_limit`` generations


class GenerationControl(Protocol):
    """Concurrent generations per user and for the installation, and stop requests, shared by all API
    processes (ADR-019 §2-3, audit SEC-03)."""

    async def acquire(
        self,
        user_id: UUID,
        run_id: UUID,
        *,
        limit: int,
        ttl_seconds: int,
        instance_limit: int | None = None,
    ) -> SlotOutcome:
        """Takes one of ``limit`` slots of the user and one of ``instance_limit`` slots of the installation
        (``None``: no installation limit); a slot not released expires after ``ttl_seconds``."""
        ...

    async def release(self, user_id: UUID, run_id: UUID) -> None: ...

    async def request_stop(self, run_id: UUID, *, ttl_seconds: int) -> None: ...

    async def stop_requested(self, run_id: UUID) -> bool: ...


class RateLimiter(Protocol):
    """Fixed-window counters."""

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitStatus:
        """Count one event and report whether it is within the limit."""
        ...

    async def peek(self, key: str, *, limit: int, window_seconds: int) -> RateLimitStatus:
        """Report whether the limit is already exhausted, without counting."""
        ...

    async def reset(self, key: str) -> None: ...


class BootstrapTokenStore(Protocol):
    """Hands the plain bootstrap token to the server operator (a file readable only on the server)."""

    @property
    def location(self) -> str: ...

    def read(self) -> str | None:
        """The token currently in the store, or ``None``."""
        ...

    def write(self, token: str) -> None: ...

    def remove(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class SessionWithUser:
    session: UserSession
    user: User


@dataclass(frozen=True, slots=True)
class UserQuery:
    """Allowlisted filters of ``GET /users`` (ADR-014). Soft-deleted users are never listed."""

    status: UserStatus | None = None
    group_id: UUID | None = None
    search: str | None = None


@dataclass(frozen=True, slots=True)
class RoleInfo:
    key: str
    name: str
    description: str
    is_system: bool
    permissions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PermissionInfo:
    key: str
    description: str


@dataclass(frozen=True, slots=True)
class SetChange[K]:
    """Result of replacing a set (roles, members): what was added and what was removed."""

    added: frozenset[K]
    removed: frozenset[K]


@dataclass(frozen=True, slots=True)
class ActivationRecord:
    user_id: UUID
    expires_at: datetime


class UserRepository(Protocol):
    async def get(self, user_id: UUID) -> User | None:
        """By id, including soft-deleted users (callers decide what a deleted user means)."""
        ...

    async def get_for_update(self, user_id: UUID) -> User | None:
        """Lock the user row until the end of the transaction."""
        ...

    async def get_by_email(self, email: str) -> User | None:
        """Lookup by canonical email among users that are not soft-deleted (disabled ones included)."""
        ...

    async def page(self, query: UserQuery, page: PageRequest) -> Page[User]: ...

    async def existing_ids(self, user_ids: frozenset[UUID]) -> frozenset[UUID]:
        """The subset of ids that belong to users that are not soft-deleted."""
        ...

    async def update(self, user: User, *, at: datetime) -> None:
        """Persist ``email``, ``display_name``, ``status`` and ``deleted_at``.

        Raises :class:`UniqueViolationError` when the email belongs to another user that is not deleted.
        """
        ...

    async def add(self, user: User) -> None: ...

    async def record_login(self, user_id: UUID, *, at: datetime, new_password_hash: str | None) -> None: ...

    async def set_password(self, user_id: UUID, *, password_hash: str, changed_at: datetime) -> None: ...


class RoleRepository(Protocol):
    async def assign(self, user_id: UUID, role_key: str, *, granted_by: UUID | None) -> None: ...

    async def roles_and_permissions(self, user_id: UUID) -> tuple[frozenset[str], frozenset[str]]:
        """Effective role keys (direct and through groups that are not deleted) and their permissions."""
        ...

    async def catalog(self) -> list[RoleInfo]: ...

    async def permission_catalog(self) -> list[PermissionInfo]: ...

    async def existing_keys(self) -> frozenset[str]: ...

    async def user_role_keys(self, user_id: UUID) -> frozenset[str]:
        """Roles assigned to the user directly."""
        ...

    async def role_keys_for_users(self, user_ids: list[UUID]) -> dict[UUID, frozenset[str]]: ...

    async def set_user_roles(
        self, user_id: UUID, role_keys: frozenset[str], *, granted_by: UUID | None
    ) -> SetChange[str]: ...

    async def group_role_keys(self, group_id: UUID) -> frozenset[str]: ...

    async def set_group_roles(
        self, group_id: UUID, role_keys: frozenset[str], *, granted_by: UUID | None
    ) -> SetChange[str]: ...

    async def lock_administrators(self) -> None:
        """Serialize every change that can remove an administrator (row lock on the ``admin`` role)."""
        ...

    async def count_active_administrators(self, *, excluding: UUID | None = None) -> int:
        """Active, not deleted users with the ``admin`` role assigned directly."""
        ...


class GroupRepository(Protocol):
    async def add(self, group: Group) -> None: ...

    async def get(self, group_id: UUID) -> Group | None:
        """A group that is not soft-deleted."""
        ...

    async def get_by_name(self, name: str) -> Group | None: ...

    async def page(self, search: str | None, page: PageRequest) -> Page[Group]: ...

    async def update(self, group: Group, *, at: datetime) -> None:
        """Persist ``name``, ``description`` and ``deleted_at``."""
        ...

    async def members(self, group_id: UUID) -> list[User]:
        """Members that are not soft-deleted, ordered by email."""
        ...

    async def member_counts(self, group_ids: list[UUID]) -> dict[UUID, int]: ...

    async def set_members(self, group_id: UUID, user_ids: frozenset[UUID]) -> SetChange[UUID]: ...

    async def groups_of_user(self, user_id: UUID) -> list[Group]: ...

    async def remove_user_from_all(self, user_id: UUID) -> None: ...

    async def clear(self, group_id: UUID) -> None:
        """Remove all members and roles of the group."""
        ...


class ActivationTokenRepository(Protocol):
    async def put(
        self, user_id: UUID, token_hash: bytes, *, expires_at: datetime, created_by: UUID | None
    ) -> None:
        """Store the user's only activation token, replacing an earlier one."""
        ...

    async def find(self, token_hash: bytes) -> ActivationRecord | None: ...

    async def delete(self, user_id: UUID) -> None: ...


@dataclass(frozen=True, slots=True)
class PasswordResetRecord:
    user_id: UUID
    created_at: datetime
    expires_at: datetime


class PasswordResetTokenRepository(Protocol):
    """The only password reset link of a user, as a SHA-256 (ADR-027 §2)."""

    async def put(
        self, user_id: UUID, token_hash: bytes, *, created_at: datetime, expires_at: datetime
    ) -> None:
        """Store the user's reset token, replacing an earlier one."""
        ...

    async def find(self, token_hash: bytes) -> PasswordResetRecord | None: ...

    async def get_for_user(self, user_id: UUID) -> PasswordResetRecord | None: ...

    async def delete(self, user_id: UUID) -> None: ...

    async def delete_expired(self, *, now: datetime) -> int: ...


class SessionRepository(Protocol):
    async def add(self, session: UserSession, token_hash: bytes) -> None: ...

    async def get_by_token_hash(self, token_hash: bytes) -> SessionWithUser | None: ...

    async def get(self, session_id: UUID) -> UserSession | None: ...

    async def list_for_user(self, user_id: UUID) -> list[UserSession]:
        """Sessions of the user that are not revoked, most recently used first."""
        ...

    async def touch(self, session_id: UUID, *, at: datetime) -> None: ...

    async def revoke(self, session_id: UUID, *, reason: SessionRevokeReason, at: datetime) -> bool:
        """Revoke if still active; ``True`` if this call revoked it."""
        ...

    async def revoke_by_token_hash(
        self, token_hash: bytes, *, reason: SessionRevokeReason, at: datetime
    ) -> UUID | None: ...

    async def revoke_all_for_user(
        self,
        user_id: UUID,
        *,
        reason: SessionRevokeReason,
        at: datetime,
        auth_method: AuthMethod | None = None,
    ) -> int:
        """Revokes the user's active sessions, only those of ``auth_method`` when it is given."""
        ...


class IdentityRepository(Protocol):
    """Identities of the OpenID Connect provider linked to users (ADR-026 §4)."""

    async def get_by_subject(self, issuer: str, subject: str) -> UserIdentity | None: ...

    async def get_for_user(self, user_id: UUID, issuer: str) -> UserIdentity | None: ...

    async def add(self, identity: UserIdentity) -> None:
        """Raises :class:`UniqueViolationError` when the pair or the user's issuer is already linked."""
        ...

    async def record_login(self, identity_id: UUID, *, at: datetime, email: str | None) -> None: ...

    async def list_for_user(self, user_id: UUID) -> list[UserIdentity]:
        """Oldest link first."""
        ...

    async def delete(self, identity_id: UUID) -> bool:
        """``True`` if this call deleted it."""
        ...


class InstanceStateRepository(Protocol):
    async def get(self) -> InstanceState: ...

    async def get_for_update(self) -> InstanceState:
        """Lock the singleton row until the end of the transaction (serializes setup)."""
        ...

    async def save(self, state: InstanceState) -> None: ...

    async def default_embedding_profile(self) -> UUID | None:
        """The profile of new knowledge bases that name none (ADR-043 §6)."""
        ...

    async def set_default_embedding_profile(self, profile_id: UUID | None) -> None: ...

    async def record_installed_version(self, version: str, *, at: datetime) -> str | None:
        """Set the installed version (ADR-041 §6) under a row lock; return the previous one."""
        ...


class MailSettingsRepository(Protocol):
    """The singleton row ``mail_settings`` (ADR-028 §1); absent until the relay is configured."""

    async def get(self) -> MailSettings | None: ...

    async def get_for_update(self) -> MailSettings | None: ...

    async def save(self, settings: MailSettings) -> None:
        """Insert or replace the row."""
        ...

    async def mark_verified(self, *, at: datetime, updated_at: datetime) -> bool:
        """Record a successful test message, unless the settings changed since ``updated_at``."""
        ...


class ApplicationSettingsRepository(Protocol):
    """The singleton row ``application_settings`` (ADR-006 §2, ADR-028): the organization name only so far."""

    async def organization_name(self) -> str | None: ...

    async def set_organization_name(self, name: str, *, at: datetime, by: UUID | None) -> None: ...


@dataclass(frozen=True, slots=True)
class AuditQuery:
    """``GET /audit/events`` filters; ``created_from`` is inclusive, ``created_to`` exclusive."""

    action: str | None = None
    actor_user_id: UUID | None = None
    target_type: str | None = None
    target_id: UUID | None = None
    outcome: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    actor: str | None = None  # part of the actor's email or name


@dataclass(frozen=True, slots=True)
class AuditUserLabel:
    display_name: str
    email: str


@dataclass(frozen=True, slots=True)
class AuditLabels:
    """Who and what an event is about, in words: resolved when the log is read, so a renamed object shows its
    current name and a deleted one none (the event keeps only identifiers, ADR-024)."""

    users: Mapping[UUID, AuditUserLabel]
    targets: Mapping[tuple[str, UUID], str]


class AuditLog(Protocol):
    async def record(self, entry: AuditEntry) -> None: ...

    async def page(self, query: AuditQuery, page: PageRequest) -> Page[AuditEvent]: ...

    async def get(self, event_id: UUID) -> AuditEvent | None: ...

    async def labels(self, events: Sequence[AuditEvent], target_types: Collection[str]) -> AuditLabels:
        """Names of the actors and of the targets whose type is in ``target_types``."""
        ...

    async def successful_since(self, since: datetime, actions: Collection[str]) -> list[AuditRecord]:
        """Successful events of ``actions`` at or after ``since``, oldest first."""
        ...

    async def count_successful_since(self, since: datetime, actions: Collection[str]) -> dict[str, int]:
        """Number of successful events per action at or after ``since`` (actions without events omitted)."""
        ...

    async def count_older_than(self, cutoff: datetime) -> int: ...

    async def delete_older_than(self, cutoff: datetime, *, limit: int) -> int:
        """Delete up to ``limit`` of the oldest records created before ``cutoff``; the number deleted.

        Retention only (ADR-024 §6): the runtime role of the services has no DELETE on the audit log, so this
        succeeds only under the schema owner role.
        """
        ...


# --- secrets at rest (ADR-016) ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EncryptedSecret:
    """AEAD output; the bytes never appear in ``repr`` (and so never in logs or tracebacks)."""

    key_id: str
    algorithm: str
    nonce: bytes = field(repr=False)
    ciphertext: bytes = field(repr=False)


class SecretDecryptionError(Exception):
    """Unknown key, corrupted ciphertext or mismatched associated data. Never carries the value."""


class SecretCipher(Protocol):
    """Encrypts secrets bound to their record: ``secret_id`` and ``kind`` are authenticated, not encrypted."""

    @property
    def primary_key_id(self) -> str: ...

    @property
    def key_ids(self) -> frozenset[str]: ...

    def encrypt(self, secret_id: UUID, kind: SecretKind, value: SecretValue) -> EncryptedSecret:
        """Always with the primary key and a fresh random nonce."""
        ...

    def decrypt(self, secret_id: UUID, kind: SecretKind, encrypted: EncryptedSecret) -> SecretValue:
        """Raises :class:`SecretDecryptionError`."""
        ...


@dataclass(frozen=True, slots=True)
class SecretRecord:
    id: UUID
    kind: SecretKind
    encrypted: EncryptedSecret
    hint: str | None


class SecretRepository(Protocol):
    async def add(self, record: SecretRecord, *, at: datetime) -> None: ...

    async def get(self, secret_id: UUID) -> SecretRecord | None: ...

    async def get_for_update(self, secret_id: UUID) -> SecretRecord | None:
        """Locks the row until the end of the transaction."""
        ...

    async def replace(
        self, secret_id: UUID, encrypted: EncryptedSecret, *, hint: str | None, at: datetime
    ) -> None:
        """A new value for the same record (the old ciphertext is overwritten)."""
        ...

    async def reencrypt(self, secret_id: UUID, encrypted: EncryptedSecret, *, at: datetime) -> None:
        """The same value under another key (rotation); sets ``rotated_at``."""
        ...

    async def delete(self, secret_id: UUID) -> None: ...

    async def count_by_key_id(self) -> dict[str, int]: ...

    async def ids_not_on_key(self, key_id: str, *, after: UUID | None, limit: int) -> list[UUID]:
        """Ids of records encrypted with any other key, ordered by id, strictly after ``after``."""
        ...


class ProviderRepository(Protocol):
    """Non-deleted AI providers. ``secret_hint`` is read from the referenced secret."""

    async def add(self, provider: AIProvider) -> None:
        """Raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def get(self, provider_id: UUID) -> AIProvider | None: ...

    async def get_for_update(self, provider_id: UUID) -> AIProvider | None: ...

    async def get_by_name(self, name: str) -> AIProvider | None: ...

    async def first_of_type(self, provider_type: ProviderType) -> AIProvider | None:
        """The oldest one."""
        ...

    async def page(self, page: PageRequest) -> Page[AIProvider]: ...

    async def update(self, provider: AIProvider, *, at: datetime) -> None:
        """Writes every mutable column, including the last test result and ``deleted_at``."""
        ...

    async def record_test(
        self, provider_id: UUID, *, at: datetime, status: TestStatus, error_code: str | None
    ) -> None: ...


class ModelConfigRepository(Protocol):
    async def list_for_provider(self, provider_id: UUID) -> list[ModelConfig]: ...

    async def get(self, provider_id: UUID, config_id: UUID) -> ModelConfig | None: ...

    async def find(self, config_id: UUID) -> ModelConfig | None:
        """By id alone, whatever the provider."""
        ...

    async def add(self, model: ModelConfig) -> None:
        """Raises :class:`UniqueViolationError` for a model ID the provider already has."""
        ...

    async def update(self, model: ModelConfig, *, at: datetime) -> None: ...

    async def delete(self, config_id: UUID) -> None: ...

    async def delete_for_provider(self, provider_id: UUID) -> int: ...


@dataclass(frozen=True, slots=True)
class EmbeddingOption:
    """An embedding profile a knowledge base may use, with its provider."""

    profile: EmbeddingProfile
    provider: AIProvider
    knowledge_bases: int  # that use it now


class EmbeddingProfileRepository(Protocol):
    async def page(self, page: PageRequest) -> Page[EmbeddingProfile]: ...

    async def options(self) -> list[EmbeddingOption]:
        """The active profiles by name."""
        ...

    async def for_model(self, provider_id: UUID, model_id: str) -> EmbeddingProfile | None:
        """The newest profile of the model that is not retired; an active one first."""
        ...

    async def get(self, profile_id: UUID) -> EmbeddingProfile | None: ...

    async def get_by_name(self, name: str) -> EmbeddingProfile | None: ...

    async def add(self, profile: EmbeddingProfile) -> None:
        """Raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def update(self, profile: EmbeddingProfile, *, at: datetime) -> None:
        """Only ``name`` and ``status`` are mutable."""
        ...

    async def count_for_provider(self, provider_id: UUID) -> int: ...

    async def lock(self, profile_id: UUID) -> bool:
        """Locks the row: nothing starts using the profile until the transaction ends. ``False``: missing."""
        ...

    async def vectors(self, profile_id: UUID) -> ProfileVectors: ...

    async def in_use(self, profile_id: UUID) -> bool:
        """:attr:`ProfileVectors.in_use` without counting the vectors."""
        ...

    async def delete_vectors(self, profile_id: UUID, *, limit: int) -> int:
        """Deletes up to ``limit`` vectors of the profile; how many."""
        ...


@dataclass(frozen=True, slots=True)
class IndexingStats:
    """Live documents of a knowledge base by processing status (API_CONTRACTS.md §4)."""

    documents_total: int = 0
    indexed: int = 0
    processing: int = 0  # pending or processing
    failed: int = 0


class KnowledgeBaseRepository(Protocol):
    """Non-deleted knowledge bases and their grants."""

    async def add(self, kb: KnowledgeBase) -> None:
        """Raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def get(self, kb_id: UUID) -> KnowledgeBase | None: ...

    async def get_for_update(self, kb_id: UUID) -> KnowledgeBase | None:
        """Lock the knowledge base row until the end of the transaction."""
        ...

    async def get_by_name(self, name: str) -> KnowledgeBase | None: ...

    async def update(self, kb: KnowledgeBase, *, at: datetime) -> None:
        """Persist ``name`` and ``description``; raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def mark_deleted(self, kb_id: UUID, *, at: datetime) -> None:
        """Soft delete; its grants and source links are removed in the same transaction."""
        ...

    async def grants(self, kb_id: UUID) -> list[KbGrant]:
        """The access list, users first, then groups, each by id."""
        ...

    async def replace_grants(
        self, kb_id: UUID, grants: Sequence[KbGrant], *, granted_by: UUID, at: datetime
    ) -> None:
        """Make the access list exactly ``grants``; unchanged entries keep ``granted_by`` and their time."""
        ...

    async def page(self, page: PageRequest, *, visible_to: UUID | None) -> Page[KnowledgeBase]:
        """All knowledge bases with ``visible_to=None``; otherwise those granted to the user directly or
        through one of their non-deleted groups."""
        ...

    async def grants_of_user(self, user_id: UUID, kb_ids: list[UUID]) -> dict[UUID, list[KbAccessLevel]]:
        """Direct and group grants of the user, per knowledge base (absent: no grant)."""
        ...

    async def indexing_stats(self, kb_ids: list[UUID]) -> dict[UUID, IndexingStats]: ...

    async def lock_shared(self, kb_ids: Sequence[UUID]) -> None:
        """Keeps the embedding profile of these knowledge bases unchanged until the transaction ends."""
        ...

    async def linked_to_source(self, source_id: UUID, *, lock: bool = False) -> list[KnowledgeBase]:
        """Live knowledge bases that include the document source."""
        ...


class AssistantRepository(Protocol):
    """Non-deleted assistants with their knowledge base ids (links to live knowledge bases only)."""

    async def add(self, assistant: Assistant) -> None:
        """With its knowledge base links; raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def get(self, assistant_id: UUID) -> Assistant | None: ...

    async def get_for_update(self, assistant_id: UUID) -> Assistant | None: ...

    async def get_by_name(self, name: str) -> Assistant | None: ...

    async def update(self, assistant: Assistant, *, at: datetime) -> None:
        """Every field and the knowledge base links; raises :class:`UniqueViolationError` for a taken name."""
        ...

    async def mark_deleted(self, assistant_id: UUID, *, at: datetime) -> None: ...

    async def page(
        self, page: PageRequest, *, usable_by: UUID | None, all_knowledge_bases: bool
    ) -> Page[Assistant]:
        """All assistants with ``usable_by=None``. Otherwise only those the user can chat with (ADR-005):
        active, with at least one knowledge base and a grant to every one of them (direct or through a
        non-deleted group) unless ``all_knowledge_bases`` (``knowledge_bases.manage``)."""
        ...

    async def get_many(self, assistant_ids: Sequence[UUID]) -> list[Assistant]:
        """The non-deleted ones among ``assistant_ids``."""
        ...

    async def names(self, assistant_ids: Sequence[UUID]) -> dict[UUID, str]:
        """Names including deleted assistants: a conversation keeps showing whom it was with."""
        ...

    async def count_using_model(self, config_id: UUID) -> int: ...

    async def count_using_provider(self, provider_id: UUID) -> int:
        """Assistants whose chat model belongs to the provider."""
        ...


class ConversationRepository(Protocol):
    """Non-deleted conversations; every read is scoped to the owner (DATABASE_SCHEMA.md §6.1)."""

    async def add(self, conversation: Conversation) -> None: ...

    async def get_owned(self, conversation_id: UUID, user_id: UUID) -> Conversation | None: ...

    async def get_owned_for_update(self, conversation_id: UUID, user_id: UUID) -> Conversation | None: ...

    async def page(
        self, user_id: UUID, page: PageRequest, *, assistant_id: UUID | None = None
    ) -> Page[Conversation]: ...

    async def rename(self, conversation_id: UUID, title: str, *, at: datetime) -> None:
        """Sets a title its owner chose (``title_source = user``, ADR-037 §3)."""
        ...

    async def set_generated_title(self, conversation_id: UUID, title: str, *, at: datetime) -> bool:
        """Sets a generated title only while the title is still automatic and the conversation not deleted;
        ``False`` when it was renamed (or deleted) meanwhile (ADR-037 §3)."""
        ...

    async def mark_deleted(self, conversation_id: UUID, *, at: datetime) -> bool:
        """``False`` when the conversation is absent or already deleted."""
        ...

    async def set_model(self, conversation_id: UUID, model_config_id: UUID | None) -> None:
        """The model chosen in the conversation (ADR-038); ``None``: the assistant's main one."""
        ...

    async def touch(self, conversation_id: UUID, *, at: datetime, title: str | None = None) -> None:
        """A new message: ``last_message_at`` (and the title, when given) move on."""
        ...

    async def purge_deleted(self, *, limit: int) -> int:
        """Removes deleted conversations with their messages and runs; returns how many."""
        ...


class MessageRepository(Protocol):
    """Messages with their citations (DATABASE_SCHEMA.md §6.2-6.3)."""

    async def page(self, conversation_id: UUID, page: PageRequest) -> Page[Message]: ...

    async def find_sent(self, user_id: UUID, client_message_id: UUID) -> tuple[Message, UUID | None] | None:
        """A user message with this client ID in any live conversation of the user, with the ID of the
        assistant message that answers it."""
        ...

    async def next_sequence(self, conversation_id: UUID) -> int:
        """Call with the conversation locked (``get_owned_for_update``)."""
        ...

    async def add(self, message: Message) -> None:
        """Raises :class:`UniqueViolationError` for a client message ID already in the conversation."""
        ...

    async def recent(self, conversation_id: UUID, *, before_sequence: int, limit: int) -> list[Message]:
        """The latest ``limit`` messages before ``before_sequence``, oldest first."""
        ...

    async def finish(
        self,
        message_id: UUID,
        *,
        content: str,
        status: MessageStatus,
        error_code: str | None,
        at: datetime,
        citations: Sequence[MessageCitation],
    ) -> None: ...

    async def fail_streaming(self, *, started_before: datetime, error_code: str, at: datetime) -> list[UUID]:
        """Messages left ``streaming`` by a process that died; returns their IDs."""
        ...


class GenerationRunRepository(Protocol):
    async def add(self, run: GenerationRun) -> None: ...

    async def get_owned(self, run_id: UUID, user_id: UUID) -> GenerationRun | None:
        """Only a run of a live conversation of ``user_id``."""
        ...

    async def get(self, run_id: UUID) -> GenerationRun | None:
        """Any run, whoever owns it: only for checks of the process itself (ADR-039 §5)."""
        ...

    async def running_in(self, conversation_id: UUID, *, started_after: datetime) -> UUID | None:
        """A ``running`` run of the conversation started after ``started_after``."""
        ...

    async def running_conversations(
        self, conversation_ids: Sequence[UUID], *, started_after: datetime
    ) -> set[UUID]:
        """Those of the conversations with a ``running`` run started after ``started_after``."""
        ...

    async def finish(self, run: GenerationRun) -> None:
        """Writes the outcome, counters and timings of ``run``."""
        ...

    async def fail_for_messages(
        self, message_ids: Sequence[UUID], *, error_code: str, at: datetime
    ) -> int: ...


class DataSourceRepository(Protocol):
    async def add(self, source: DataSource) -> None: ...

    async def attach(self, kb_id: UUID, source_id: UUID, *, at: datetime) -> None: ...

    async def upload_source_of(self, kb_id: UUID) -> DataSource | None: ...

    async def rename(self, source_id: UUID, name: str, *, at: datetime) -> None: ...

    async def mark_deleted(self, source_id: UUID, *, at: datetime) -> None: ...

    async def get(self, source_id: UUID) -> DataSource | None:
        """Including deleted sources (callers check ``deleted_at``)."""
        ...

    async def linked_to(self, kb_id: UUID) -> list[DataSource]:
        """The non-deleted sources included in the knowledge base."""
        ...

    async def get_for_update(self, source_id: UUID) -> DataSource | None:
        """Locks the row: configuration changes, OAuth completion and sync checkpoints are serialized."""
        ...

    async def save(self, source: DataSource, *, at: datetime) -> None:
        """Writes the mutable fields (name, status, config, sync state); ``updated_at = at``."""
        ...

    async def knowledge_base_of(self, source_ids: Sequence[UUID]) -> dict[UUID, UUID]:
        """The knowledge base of each source (a source belongs to one, ADR-020 §6)."""
        ...

    async def page(
        self, page: PageRequest, *, visible_to: UUID | None, knowledge_base_id: UUID | None = None
    ) -> Page[DataSource]:
        """Non-deleted sources of non-deleted knowledge bases: all of them with ``visible_to=None``,
        otherwise those of knowledge bases granted to the user directly or through a group; only those of
        ``knowledge_base_id`` when given."""
        ...

    async def detach(self, source_id: UUID) -> None:
        """Removes the source from its knowledge base (on deletion)."""
        ...

    async def due_for_sync(self, now: datetime, *, limit: int) -> list[UUID]:
        """Active, non-deleted sources whose ``next_sync_at`` has come and that have no active sync job,
        the longest overdue first."""
        ...


class SourceCredentialRepository(Protocol):
    async def get(self, source_id: UUID) -> SourceCredentials | None: ...

    async def add(self, credentials: SourceCredentials) -> None: ...

    async def save(self, credentials: SourceCredentials) -> None: ...

    async def delete(self, source_id: UUID) -> None: ...

    async def revoke_for_type(self, source_type: DataSourceType, *, at: datetime) -> int:
        """Mark the credentials of every live source of the type ``revoked`` and those sources ``error``
        (``connector_auth_revoked``): their OAuth client was replaced or removed (ADR-034 §2). Returns the
        number of sources affected."""
        ...


class ConnectorSettingsRepository(Protocol):
    """Rows of ``connector_settings`` (ADR-034 §1), one per source type."""

    async def get(self, source_type: DataSourceType) -> ConnectorSettings | None: ...

    async def get_for_update(self, source_type: DataSourceType) -> ConnectorSettings | None: ...

    async def save(self, settings: ConnectorSettings) -> None:
        """Insert or replace the row of ``settings.source_type``."""
        ...

    async def delete(self, source_type: DataSourceType) -> None: ...


class SyncJobRepository(Protocol):
    async def add(self, job: SyncJob) -> None:
        """Raises :class:`UniqueViolationError` when the source already has an active job (the partial
        unique index); callers lock the source row and check :meth:`active_for_source` first."""
        ...

    async def get(self, job_id: UUID) -> SyncJob | None: ...

    async def get_for_update(self, job_id: UUID) -> SyncJob | None:
        """Locks the row (after the source row: the order every writer uses)."""
        ...

    async def save(self, job: SyncJob) -> None:
        """Writes status, mode, cursors, stats, attempt, error and timestamps; ``updated_at`` too."""
        ...

    async def set_task_id(self, job_id: UUID, task_id: str | None) -> None: ...

    async def active_for_source(self, source_id: UUID) -> SyncJob | None:
        """The queued or running job of the source, if any."""
        ...

    async def cancel_active(self, source_id: UUID, *, error_code: str, at: datetime) -> int:
        """Queued or running jobs of the source become ``cancelled``; how many."""
        ...

    async def unpublished(self, *, idle_since: datetime, limit: int) -> list[UUID]:
        """``queued`` jobs without a task ID, unchanged since ``idle_since``: the broker never got them."""
        ...

    async def stalled(self, *, idle_since: datetime, limit: int) -> list[UUID]:
        """``running`` jobs without a checkpoint since ``idle_since``: their worker died or was stopped."""
        ...

    async def page(self, query: JobQuery, page: PageRequest) -> Page[SyncJob]:
        """``GET /jobs?type=sync``: ``source_ids`` limits jobs to these sources."""
        ...


@dataclass(frozen=True, slots=True)
class DocumentQuery:
    """``GET /documents``: the sources of one knowledge base (resolved by the use case) and allowlisted
    filters. Deleted documents are never listed."""

    source_ids: tuple[UUID, ...]
    status: DocumentStatus | None = None
    search: str | None = None


@dataclass(frozen=True, slots=True)
class JobQuery:
    """``GET /jobs`` filters; ``source_ids`` limits jobs to these sources (for ingestion jobs, through
    their documents)."""

    status: JobStatus | None = None
    source_ids: tuple[UUID, ...] | None = None


class DocumentRepository(Protocol):
    async def add(self, document: Document) -> None: ...

    async def get(self, document_id: UUID) -> Document | None:
        """Including deleted documents (callers check ``deleted_at``)."""
        ...

    async def get_for_update(self, document_id: UUID) -> Document | None:
        """Locks the row: deletion, reindex and retry of one document are serialized."""
        ...

    async def page(self, query: DocumentQuery, page: PageRequest) -> Page[Document]: ...

    async def versions(self, document_id: UUID) -> list[DocumentVersion]:
        """Newest first."""
        ...

    async def latest_versions(self, document_ids: Sequence[UUID]) -> dict[UUID, DocumentVersion]:
        """The highest-numbered version of each document."""
        ...

    async def live_in_sources_for_update(self, source_ids: Sequence[UUID]) -> list[Document]:
        """Non-deleted documents of the sources, locked, by id."""
        ...

    async def mark_deleted_in_source(
        self, source_id: UUID, reason: DeletionReason, *, at: datetime
    ) -> list[UUID]:
        """Soft delete every live document of the source; their ids."""
        ...

    async def mark_deleted(self, document_id: UUID, reason: DeletionReason, *, at: datetime) -> None:
        """Soft delete: the document leaves retrieval and listings at once (§8)."""
        ...

    async def reset_version(self, version_id: UUID, *, at: datetime) -> None:
        """A ``failed`` version becomes ``pending`` again for a retry or reindex (other states unchanged)."""
        ...

    async def deleted_unpurged(self, *, deleted_before: datetime, limit: int) -> list[UUID]: ...

    async def mark_purged(self, document_id: UUID, *, at: datetime) -> None:
        """``purged_at`` on the document; its versions become ``deleted`` without an active chunk set."""
        ...

    async def add_version(self, version: DocumentVersion) -> None: ...

    async def get_version(self, version_id: UUID) -> DocumentVersion | None: ...

    async def set_status(self, document_id: UUID, status: DocumentStatus, *, at: datetime) -> None: ...

    async def set_mime_type(
        self, document_id: UUID, version_id: UUID, mime_type: str, *, at: datetime
    ) -> None:
        """The type confirmed from the whole file, on the document and its version."""
        ...

    async def fail_version(
        self, version_id: UUID, *, error_code: str, error_message: str, at: datetime
    ) -> None: ...

    async def record_extraction(
        self,
        version_id: UUID,
        *,
        extracted_storage_key: str,
        parser: str,
        page_count: int | None,
        at: datetime,
    ) -> None:
        """Stage 7 result: where the normalized document is and which parser produced it. A ``ready`` version
        (parsed again by a reindex, ADR-036) stays ``ready``; any other becomes ``processing``."""
        ...

    async def live_by_external_id(
        self, source_id: UUID, external_id: str, *, lock: bool = False
    ) -> Document | None:
        """The live document of the source with that source ID (unique among live documents)."""
        ...

    async def live_external_ids(self, source_id: UUID) -> dict[str, UUID]:
        """Source ID -> document ID of every live document of the source."""
        ...

    async def with_excess_outdated(self, keep: int, *, limit: int) -> list[UUID]:
        """Live documents with more than ``keep`` ``outdated`` versions, or with ``deleted`` versions left
        over by an interrupted prune (DATABASE_SCHEMA.md §8)."""
        ...

    async def mark_versions_deleted(self, version_ids: Sequence[UUID], *, at: datetime) -> None:
        """The versions leave every lookup (status ``deleted``, no active chunk set)."""
        ...

    async def delete_versions(self, version_ids: Sequence[UUID]) -> int:
        """Removes ``deleted`` version rows; jobs keep their row with ``document_version_id`` unset."""
        ...

    async def version_with_checksum(
        self, document_id: UUID, checksum_sha256: bytes
    ) -> DocumentVersion | None:
        """The version of the document with that content, if any (``UNIQUE (document_id, checksum)``)."""
        ...

    async def update_source_fields(
        self,
        document_id: UUID,
        *,
        filename: str,
        external_etag: str | None,
        source_metadata: Mapping[str, str],
        at: datetime,
    ) -> None:
        """Name, revision and source metadata as the source reports them (a sync; no reindexing)."""
        ...

    async def has_ancestor(self, source_id: UUID, folder_id: str, *, outside: str | None = None) -> bool:
        """Whether a live document of the source lies under the folder (``source_metadata.ancestors``);
        with ``outside``, only documents whose stored path does not start with that prefix count."""
        ...

    async def activate_version(
        self,
        document_id: UUID,
        version_id: UUID,
        *,
        chunk_set: int,
        extraction_revision: int,
        at: datetime,
    ) -> UUID | None:
        """Stage 11, in the caller's transaction: the version becomes ``ready`` with ``chunk_set`` active
        (built from text of ``extraction_revision``) and the document's current version; the previous current
        version becomes ``outdated`` (returned)."""
        ...


@dataclass(frozen=True, slots=True)
class ChunkToEmbed:
    id: UUID
    content: str


@dataclass(frozen=True, slots=True)
class NewEmbedding:
    chunk_id: UUID
    vector: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class StoredChunk:
    """A chunk as the source viewer shows it (API_CONTRACTS.md §2.11)."""

    id: UUID
    chunk_index: int
    content: str
    page_start: int | None
    page_end: int | None
    section_path: tuple[str, ...]
    sheet_name: str | None
    row_start: int | None
    row_end: int | None


@dataclass(frozen=True, slots=True)
class ChunkNeighbourhood:
    chunk: StoredChunk
    before: tuple[StoredChunk, ...]
    after: tuple[StoredChunk, ...]


class ChunkRepository(Protocol):
    """Chunks (stage 8) and their vectors (stage 9). Inserts ignore rows that already exist: a retried or
    concurrent run of the same job never duplicates them (SC-09)."""

    async def chunk_sets(self, version_id: UUID) -> list[int]:
        """Distinct ``chunk_set`` numbers of the version, ascending."""
        ...

    async def add_chunks(
        self,
        *,
        document_id: UUID,
        version_id: UUID,
        data_source_id: UUID,
        chunk_set: int,
        drafts: Sequence[ChunkDraft],
    ) -> None: ...

    async def count(self, version_id: UUID, chunk_set: int) -> int: ...

    async def without_embedding(
        self, version_id: UUID, chunk_set: int, profile_id: UUID, *, limit: int
    ) -> list[ChunkToEmbed]:
        """The next chunks of the set (by ``chunk_index``) that have no vector for the profile."""
        ...

    async def add_embeddings(
        self,
        *,
        profile_id: UUID,
        version_id: UUID,
        data_source_id: UUID,
        dimensions: int,
        embeddings: Sequence[NewEmbedding],
    ) -> None: ...

    async def embedding_count(self, version_id: UUID, chunk_set: int, profile_id: UUID) -> int: ...

    async def delete_for_document(self, document_id: UUID) -> int:
        """All chunks of the document; their vectors go with them (``ON DELETE CASCADE``)."""
        ...

    async def delete_for_versions(self, version_ids: Sequence[UUID]) -> int:
        """All chunks of the versions, with their vectors."""
        ...

    async def delete_inactive_sets(self, *, limit: int) -> int:
        """Chunks of ``ready`` and ``outdated`` versions outside their active set (left by reindexes,
        cancelled or failed runs), only for documents without a queued or running job; at most ``limit``
        rows."""
        ...

    async def around(
        self, document_id: UUID, version_id: UUID, chunk_id: UUID, *, neighbours: int
    ) -> ChunkNeighbourhood | None:
        """The chunk if it belongs to that version of that document, with up to ``neighbours`` chunks of the
        same chunk set on each side (by ``chunk_index``)."""
        ...


class ChunkSearch(Protocol):
    """The two retrieval branches (ARCHITECTURE.md §9.4). Every query carries all filters of
    DATABASE_SCHEMA.md §5.11 in SQL: the scope's sources, a live document, its current ``ready`` version and
    the active ``chunk_set``; the vector branch also the scope's profile (ADR-017 §3)."""

    async def by_vector(
        self, scope: RetrievalScope, vector: Sequence[float], *, limit: int
    ) -> list[ChunkHit]:
        """Nearest chunks first; ``score`` is the similarity (higher is closer)."""
        ...

    async def by_keywords(self, scope: RetrievalScope, query: str, *, limit: int) -> list[ChunkHit] | None:
        """Full-text matches, best first (ADR-018); ``None`` when the query has no searchable words."""
        ...


class VectorIndexManager(Protocol):
    """Per-profile partial HNSW indexes (ADR-017 §2). DDL is built only from the stored profile."""

    async def is_ready(self, profile: EmbeddingProfile) -> bool: ...

    async def ensure(self, profile: EmbeddingProfile) -> bool:
        """Creates the index (the schema owner's function, ADR-024), replacing an invalid one; ``True`` if it
        was created."""
        ...

    async def drop(self, profile_id: UUID) -> bool: ...


class EmbeddingMigrationRepository(Protocol):
    """Moves of knowledge bases to another embedding profile (ADR-042). "Live documents" are the current
    ``ready`` versions of non-deleted documents in the sources of the migration's live knowledge bases:
    exactly what retrieval searches."""

    async def add(self, migration: EmbeddingMigration) -> None:
        """Raises :class:`UniqueViolationError` when a knowledge base is in a running migration."""
        ...

    async def get(self, migration_id: UUID) -> EmbeddingMigration | None: ...

    async def get_for_update(self, migration_id: UUID) -> EmbeddingMigration | None: ...

    async def finish(self, migration: EmbeddingMigration) -> None:
        """Writes the final status; the knowledge bases may join another migration."""
        ...

    async def page(
        self, page: PageRequest, *, status: EmbeddingMigrationStatus | None = None
    ) -> Page[EmbeddingMigration]: ...

    async def running(self) -> list[UUID]: ...

    async def running_for(self, kb_ids: Sequence[UUID]) -> list[EmbeddingMigration]:
        """Running migrations that include any of the knowledge bases."""
        ...

    async def progress(self, migration: EmbeddingMigration, *, limit: int) -> MigrationProgress:
        """``limit``: how many blocked documents to name."""
        ...

    async def documents_to_embed(
        self, migration: EmbeddingMigration, *, limit: int
    ) -> list[tuple[UUID, UUID]]:
        """``(document, version)`` of live documents that lack vectors of the target profile, have no queued
        or running job and were not refused in this migration."""
        ...

    async def incomplete(self, migration: EmbeddingMigration) -> bool:
        """Whether any chunk of a live document lacks a vector of the target profile."""
        ...

    async def unfinished_jobs(self, migration_id: UUID) -> int: ...

    async def cancel_jobs(self, migration_id: UUID, code: str, *, at: datetime) -> int: ...

    async def forget_refused(self, migration_id: UUID) -> int:
        """The documents of failed, dead and cancelled jobs count as not tried; how many jobs."""
        ...

    async def assistants_of(self, kb_ids: Sequence[UUID]) -> dict[UUID, tuple[UUID, ...]]:
        """Live assistants that search any of the knowledge bases, with all their live knowledge bases."""
        ...

    async def longest_chunk(self, kb_ids: Sequence[UUID]) -> int:
        """Tokens of the longest chunk in the live documents of the knowledge bases; 0 without documents."""
        ...

    async def switch(
        self, migration: EmbeddingMigration, assistant_ids: Sequence[UUID], *, at: datetime
    ) -> None:
        """The knowledge bases and the assistants use the target profile from the commit on."""
        ...


@dataclass(frozen=True, slots=True)
class ProfileVectors:
    """What is stored for an embedding profile, and what still needs it."""

    vectors: int
    knowledge_bases: int  # live ones that search with this profile
    migrations: int  # running ones that build its vectors

    @property
    def in_use(self) -> bool:
        return self.knowledge_bases > 0 or self.migrations > 0


class IngestionJobRepository(Protocol):
    async def add(self, job: IngestionJob) -> None:
        """Raises :class:`UniqueViolationError` for a taken idempotency key."""
        ...

    async def get(self, job_id: UUID) -> IngestionJob | None: ...

    async def get_for_update(self, job_id: UUID) -> IngestionJob | None:
        """Locks the row: two deliveries of one job never run its stages at the same time."""
        ...

    async def save(self, job: IngestionJob) -> None:
        """Writes status, stage, result, attempt, error and timestamps."""
        ...

    async def set_task_id(self, job_id: UUID, task_id: str | None) -> None:
        """``None`` while the job waits to be published: the maintenance sweep sends it again."""
        ...

    async def cancel_unfinished(self, document_ids: Sequence[UUID], code: str, *, at: datetime) -> int:
        """Cancel the queued and running jobs of the documents; how many."""
        ...

    async def unfinished_for_documents(self, document_ids: Sequence[UUID]) -> set[UUID]:
        """The documents among ``document_ids`` that are being processed: with a queued or running job other
        than ``embed``, which only adds vectors to the present chunks."""
        ...

    async def unfinished_for_document(self, document_id: UUID) -> list[IngestionJob]:
        """``queued`` and ``running`` jobs of the document, locked."""
        ...

    async def page(self, query: JobQuery, page: PageRequest) -> Page[IngestionJob]: ...

    async def unpublished(self, *, idle_since: datetime, limit: int) -> list[IngestionJob]:
        """``queued`` jobs without a task ID, unchanged since ``idle_since``."""
        ...


@dataclass(frozen=True, slots=True)
class OutgoingMail:
    """One plain-text message to one recipient (ADR-027 §4). The adapter adds sender, date and message ID."""

    to: str
    subject: str
    text: str


class MailDeliveryError(Exception):
    """The message was not delivered. ``reason`` is a fixed code (``connection_failed``, ``tls_failed``,
    ``starttls_unavailable``, ``auth_failed``, ``rejected``, ``egress_denied``); ``smtp_code`` is the
    server's reply code when there is one. The server's reply text is never kept: it may echo addresses or
    credentials."""

    def __init__(self, reason: str, *, transient: bool, smtp_code: int | None = None) -> None:
        super().__init__(reason if smtp_code is None else f"{reason} ({smtp_code})")
        self.reason, self.transient, self.smtp_code = reason, transient, smtp_code


class MailSender(Protocol):
    """Outgoing mail through the organization's relay (ADR-027 §1). Raises :class:`MailDeliveryError`."""

    async def send(self, mail: OutgoingMail) -> None: ...


@dataclass(frozen=True, slots=True)
class RelayConfig:
    """Everything needed to reach the relay, wherever it was configured (ADR-028 §1)."""

    source: MailSettingsSource
    host: str
    port: int
    security: MailSecurity
    sender: str
    username: str | None = None
    password: SecretValue | None = field(default=None, repr=False)


class MailAvailability(Protocol):
    """Whether mail can go out now (a relay and ``PUBLIC_URL``); the settings may change at runtime."""

    async def configured(self) -> bool: ...


class MailSenderFactory(Protocol):
    """Builds the SMTP adapter for a relay; the connection follows the network policy (ADR-007)."""

    def create(self, config: RelayConfig) -> MailSender: ...


class JobQueueUnavailableError(Exception):
    """The broker is unreachable; the job stays ``queued`` in the database and is sent again later."""


class LocalModelRepository(Protocol):
    """The rows of ``local_models`` (ADR-043 §5), created by the migration."""

    async def get(self, key: str) -> LocalModel | None: ...

    async def get_for_update(self, key: str) -> LocalModel | None: ...

    async def save(self, model: LocalModel) -> None: ...

    async def renew(
        self,
        key: str,
        operation_id: UUID,
        lease_id: UUID,
        *,
        status: InstallationStatus,
        stage: InstallStage | None,
        downloaded_bytes: int,
        expires_at: datetime,
    ) -> bool:
        """Progress and a longer lease; ``False``: the operation was replaced or somebody else has it."""
        ...

    async def release(self, key: str, lease_id: UUID) -> None: ...

    async def usage(self, model_id: str) -> ModelUsage:
        """Who needs the vectors of the local model ``model_id`` (profiles of the local provider only)."""
        ...


class JobQueue(Protocol):
    """Publishes job IDs to the workers. Messages carry only the ID: the worker reloads and re-checks the
    state (ADR-008, Security considerations)."""

    async def enqueue_ingestion(self, job_id: UUID) -> str:
        """Stages 2-7 on the ``ingestion`` queue (no network). Returns the broker task ID.

        Raises :class:`JobQueueUnavailableError` (all methods)."""
        ...

    async def enqueue_indexing(self, job_id: UUID) -> str:
        """Stages 8-12 on the ``embeddings`` queue (the worker that may reach embedding providers)."""
        ...

    async def enqueue_vector_index(self, profile_id: UUID) -> str:
        """``ensure_vector_index`` on the ``maintenance`` queue (ADR-017 §2)."""
        ...

    async def enqueue_model_operation(self, operation_id: UUID) -> str:
        """``run_operation`` of the local model on the ``models`` queue (ADR-043 §4)."""
        ...

    async def enqueue_embedding_migration(self, migration_id: UUID) -> str:
        """``advance_embedding_migration`` on the ``maintenance`` queue (ADR-042)."""
        ...

    async def enqueue_vector_deletion(self, profile_id: UUID) -> str:
        """``delete_profile_vectors`` on the ``maintenance`` queue: an unused profile's vectors (ADR-042)."""
        ...

    async def enqueue_purge(self, document_id: UUID) -> str:
        """``purge_document`` on the ``maintenance`` queue: derived data and files of a deleted document."""
        ...

    async def enqueue_sync(self, job_id: UUID) -> str:
        """A sync job on the ``connectors`` queue (the worker with network and secrets, ADR-020 §8)."""
        ...

    async def enqueue_usage_recalculation(self, job_id: UUID) -> str:
        """A cost recalculation on the ``maintenance`` queue (ADR-031 §4)."""
        ...

    async def enqueue_billing_sync(self, provider_id: UUID, *, requested_by: UUID | None) -> str:
        """A billing sync of one provider on the ``connectors`` queue (ADR-031 §6); IDs only."""
        ...


class MailQueue(Protocol):
    """Hands a message to ``worker-mail`` (ADR-028 §4). ``params`` are identifiers and canonical addresses
    only, never a token or a code: the worker issues those when it sends, so they never pass through the
    broker. The worker also decides whether a message goes out at all (a reset for an unknown address does
    not), so the caller's answer and timing do not depend on it. Raises :class:`JobQueueUnavailableError`."""

    async def enqueue_mail(self, template: MailTemplate, params: Mapping[str, str]) -> None: ...


class UnitOfWork(Protocol):
    """One database transaction. Leaving the context without ``commit()`` rolls back."""

    users: UserRepository
    roles: RoleRepository
    groups: GroupRepository
    activations: ActivationTokenRepository
    password_resets: PasswordResetTokenRepository
    sessions: SessionRepository
    identities: IdentityRepository
    instance: InstanceStateRepository
    mail_settings: MailSettingsRepository
    connector_settings: ConnectorSettingsRepository
    application_settings: ApplicationSettingsRepository
    secrets: SecretRepository
    providers: ProviderRepository
    models: ModelConfigRepository
    embedding_profiles: EmbeddingProfileRepository
    embedding_migrations: EmbeddingMigrationRepository
    local_models: LocalModelRepository
    knowledge_bases: KnowledgeBaseRepository
    assistants: AssistantRepository
    conversations: ConversationRepository
    messages: MessageRepository
    generation_runs: GenerationRunRepository
    data_sources: DataSourceRepository
    source_credentials: SourceCredentialRepository
    sync_jobs: SyncJobRepository
    documents: DocumentRepository
    ingestion_jobs: IngestionJobRepository
    chunks: ChunkRepository
    search: ChunkSearch
    audit: AuditLog
    usage: UsageRepository
    usage_limits: UsageLimitRepository
    notifications: NotificationRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...


UnitOfWorkFactory = Callable[[], UnitOfWork]

"""Composition root: wires infrastructure adapters into application use cases (ARCHITECTURE.md §7).

Used by the API lifespan now and by Celery workers later, so both roles share the same wiring.
"""

from __future__ import annotations

import importlib.metadata
import logging
import socket
import tempfile
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from ipaddress import ip_network
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from plummy.application.assistants.use_cases import (
    CreateAssistant,
    DeleteAssistant,
    GetAssistant,
    ListAssistants,
    UpdateAssistant,
)
from plummy.application.audit_events import GetAuditEvent, ListAuditEvents
from plummy.application.auth.account import (
    ChangePassword,
    ListMySessions,
    RevokeMySession,
    UpdateMyProfile,
)
from plummy.application.auth.activation import ActivateAccount
from plummy.application.auth.general_limit import GeneralRateLimit
from plummy.application.auth.oidc import CompleteSignIn, OidcPolicy, StartSignIn
from plummy.application.auth.password_reset import (
    CompletePasswordReset,
    PasswordResetAvailability,
    RequestPasswordReset,
    SendPasswordResetMail,
)
from plummy.application.auth.sessions import SessionIssuer, SessionPolicy
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.auth.use_cases import AuthenticateSession, Login, Logout
from plummy.application.chat.background import BackgroundGenerations, FollowGeneration
from plummy.application.chat.conversations import (
    CreateConversation,
    DeleteConversation,
    GetConversation,
    ListConversations,
    ListMessages,
    LiveRuns,
    RenameConversation,
)
from plummy.application.chat.runs import StopGeneration, SweepChat
from plummy.application.chat.send import SendMessage
from plummy.application.documents.upload import UploadDocument
from plummy.application.documents.use_cases import (
    DeleteDocument,
    GetDocument,
    ListDocuments,
    ListDocumentVersions,
    ReindexDocument,
    ReindexKnowledgeBase,
)
from plummy.application.documents.viewer import OpenOriginalFile, ViewSource
from plummy.application.evaluation.runner import RunRetrievalEvaluation
from plummy.application.groups.use_cases import (
    CreateGroup,
    DeleteGroup,
    GetGroup,
    ListGroups,
    SetGroupMembers,
    SetGroupRoles,
    UpdateGroup,
)
from plummy.application.health import CheckReadiness
from plummy.application.ingestion.indexing import RunIndexingJob
from plummy.application.ingestion.maintenance import (
    CleanupQuarantine,
    PruneDocumentVersions,
    PurgeDocument,
    RequeueJobs,
    SweepDeletedDocuments,
)
from plummy.application.ingestion.parsing import ParserRegistry
from plummy.application.ingestion.pipeline import RunIngestionJob
from plummy.application.jobs.use_cases import (
    CancelJob,
    CancelSyncJob,
    GetJob,
    GetSyncJob,
    ListJobs,
    ListSyncJobs,
    RetryJob,
)
from plummy.application.knowledge.embedding_migrations import (
    AdvanceEmbeddingMigration,
    CancelEmbeddingMigration,
    GetEmbeddingMigration,
    ListEmbeddingMigrations,
    RetryEmbeddingMigration,
    StartEmbeddingMigration,
)
from plummy.application.knowledge.profiles import (
    DeleteProfileVectors,
    GetProfileVectors,
    RequestVectorDeletion,
)
from plummy.application.knowledge.use_cases import (
    CreateKnowledgeBase,
    DeleteKnowledgeBase,
    GetKnowledgeBase,
    GetKnowledgeBaseAccess,
    ListKnowledgeBases,
    ReplaceKnowledgeBaseAccess,
    UpdateKnowledgeBase,
)
from plummy.application.knowledge.vector_index import EnsureVectorIndex
from plummy.application.local_models.activation import ChooseEmbeddingProvider, ListEmbeddingProviders
from plummy.application.local_models.operation import ResendModelOperation, RunModelOperation
from plummy.application.local_models.use_cases import (
    CancelModelDownload,
    CheckLocalModel,
    DeleteLocalModel,
    DownloadModel,
    GetLocalModel,
    LoadModel,
    LocalModels,
    UnloadModel,
    UpdateModelSettings,
)
from plummy.application.mail.dispatch import MAIL_MAX_ATTEMPTS, DispatchMail, param
from plummy.application.mail.settings import (
    CheckMailSettings,
    GetMailSettings,
    MailConfiguration,
    UpdateMailSettings,
)
from plummy.application.maintenance.audit_retention import PruneAuditLog
from plummy.application.maintenance.deletions import ExportDeletions, ReapplyDeletions
from plummy.application.maintenance.objects import ExportObjects, ImportObjects
from plummy.application.notifications import (
    CountUnreadNotifications,
    ListMyNotifications,
    MarkAllNotificationsRead,
    MarkNotificationRead,
    Notifier,
)
from plummy.application.ports import (
    Clock,
    OutgoingMail,
    PasswordHasher,
    RelayConfig,
    SecretCipher,
    UnitOfWorkFactory,
)
from plummy.application.providers.embedding_profiles import (
    CreateEmbeddingProfile,
    GetEmbeddingProfile,
    ListEmbeddingProfiles,
    TestEmbeddingProfile,
    UpdateEmbeddingProfile,
)
from plummy.application.providers.use_cases import (
    CreateModel,
    CreateProvider,
    DeleteModel,
    DeleteProvider,
    GetProvider,
    ListModels,
    ListProviders,
    TestProvider,
    UpdateModel,
    UpdateProvider,
)
from plummy.application.retrieval.use_cases import RetrieveChunks, SearchKnowledgeBase
from plummy.application.roles.use_cases import ListPermissions, ListRoles
from plummy.application.secret_storage.use_cases import GetSecretsStatus, RotateSecrets
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.setup.use_cases import (
    CreateAdministrator,
    GetSetupStatus,
    InitializeInstance,
    IssueBootstrapToken,
    ResetPassword,
)
from plummy.application.setup.wizard import SendSetupCode, SetupWizard
from plummy.application.sources.ports import OAuthClientConfig
from plummy.application.sources.providers import (
    ConnectorSettingsService,
    DeleteConnectorSettings,
    ListConnectorSettings,
    SourceProviderRegistry,
    UpdateConnectorSettings,
)
from plummy.application.sources.sync import RunSyncJob, ScheduleSyncs
from plummy.application.sources.use_cases import (
    BrowseDataSource,
    CompleteOAuth,
    CreateDataSource,
    DeleteDataSource,
    DisconnectDataSource,
    GetDataSource,
    ListDataSources,
    RequestSync,
    StartOAuth,
    UpdateDataSource,
    ValidateDataSource,
)
from plummy.application.system.updates import CheckForUpdates, GetUpdateStatus, PublishedRelease
from plummy.application.system.upgrade import RecordInstalledVersion
from plummy.application.system.use_cases import (
    AllowlistEntryView,
    GetInstanceSettings,
    InstanceSettingsView,
    OidcSettingsView,
    SecretsSettingsView,
    SmtpSettingsView,
)
from plummy.application.usage.billing import (
    DeleteBilling,
    GetBilling,
    RequestBillingSync,
    RunBillingSync,
    ScheduleBillingSyncs,
    SetBilling,
    TestBilling,
)
from plummy.application.usage.limits import (
    CheckUsageLimits,
    CreateUsageLimit,
    DeleteUsageLimit,
    GetChatLimits,
    GetMyUsageLimit,
    ListUsageLimits,
    UpdateUsageLimit,
    UsageLimitGuard,
)
from plummy.application.usage.notice_mail import UsageMailNotices
from plummy.application.usage.prices import (
    CreatePrice,
    GetRecalculation,
    ListPrices,
    ListRecalculations,
    RequestRecalculation,
    ResendRecalculations,
    RunRecalculation,
    UpdatePrice,
)
from plummy.application.usage.retention import PruneUsage
from plummy.application.usage.stats import (
    ExportUsageEvents,
    GetUsageBreakdown,
    GetUsageReconciliation,
    GetUsageSummary,
    GetUsageTimeseries,
    ListUsageEvents,
)
from plummy.application.users.mail import UserMailer, UserMailNotices
from plummy.application.users.use_cases import (
    ActivationLinks,
    CreateUser,
    DeleteUser,
    GetUser,
    ListUserIdentities,
    ListUsers,
    ReissueActivation,
    RevokeUserSessions,
    SendInvitation,
    SetUserRoles,
    UnlinkUserIdentity,
    UpdateUser,
)
from plummy.core.config import ConfigurationError, Settings, SetupMode, StorageBackend
from plummy.core.instance_config import InstanceConfig, build_egress_policy, load_instance_config
from plummy.core.model_files import load_model_spec
from plummy.core.network.addresses import IPAddress
from plummy.core.network.errors import EgressDeniedError
from plummy.core.network.policy import AllowlistEntry, EgressPolicy, EgressPurpose
from plummy.core.network.urls import parse_egress_url, parse_ip
from plummy.core.version import get_version
from plummy.domain.file_types import DocumentFormat
from plummy.domain.knowledge import DataSourceType
from plummy.domain.local_models import BGE_M3, LocalModelSpec
from plummy.domain.mail import MailSecurity, MailSettingsSource, MailTemplate
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.chunking.structured import StructuredChunker
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db import create_engine, create_session_factory
from plummy.infrastructure.db.checks import DatabaseCheck, MigrationsCheck, SecretsCheck
from plummy.infrastructure.db.migrations import get_expected_heads
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.db.usage import (
    SqlUsageCosts,
    SqlUsageRecorder,
    SqlUsageRetention,
    SqlUsageRollups,
)
from plummy.infrastructure.db.usage_stats import SqlUsageStats
from plummy.infrastructure.db.vector_index import PgVectorIndexManager
from plummy.infrastructure.http.egress_audit import EgressDenialAuditor
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.identity.oidc import OidcClient, ProviderMetadata
from plummy.infrastructure.integrations.ai.factory import HttpProviderGateway
from plummy.infrastructure.integrations.billing.gateway import HttpBillingGateway
from plummy.infrastructure.integrations.releases.github import GitHubReleaseFeed
from plummy.infrastructure.integrations.sources.factory import HttpSourceProviderFactory
from plummy.infrastructure.integrations.sources.yandex_common import YandexEndpoints
from plummy.infrastructure.local_models.files import HubModelFiles
from plummy.infrastructure.local_models.service import PROVIDER_TYPE as EMBEDDING_SERVICE_PROVIDER
from plummy.infrastructure.local_models.service import EmbeddingServiceClient
from plummy.infrastructure.mail.smtp import SmtpMailSenderFactory
from plummy.infrastructure.parsing.isolated import IsolatedParser
from plummy.infrastructure.parsing.text import PlainTextParser
from plummy.infrastructure.queue.celery_queue import CeleryJobQueue
from plummy.infrastructure.redis import create_redis_client
from plummy.infrastructure.redis.chat_events import RedisChatEventLog
from plummy.infrastructure.redis.checks import RedisCheck
from plummy.infrastructure.redis.generation_control import RedisGenerationControl
from plummy.infrastructure.redis.oauth_state import RedisOAuthStateStore
from plummy.infrastructure.redis.rate_limiter import RedisRateLimiter
from plummy.infrastructure.redis.sign_in_state import RedisSignInStateStore
from plummy.infrastructure.redis.update_status import RedisUpdateStatusStore
from plummy.infrastructure.security.bootstrap_store import FileBootstrapTokenStore
from plummy.infrastructure.security.passwords import Argon2PasswordHasher
from plummy.infrastructure.security.secret_cipher import AesGcmSecretCipher, KeyRingError, load_keyring
from plummy.infrastructure.storage.local import LocalFileStorage, StorageCheck
from plummy.infrastructure.storage.s3 import S3Storage, S3StorageCheck
from plummy.infrastructure.storage.sigv4 import Credentials
from plummy.workers.app import DEFAULT_NAMESPACE

logger = logging.getLogger(__name__)
API_CONNECTOR_ATTEMPTS = 2  # a request waits for the provider: little room for backoff
WORKER_CONNECTOR_ATTEMPTS = 5  # per request in a sync job (ADR-020 §8)


@dataclass(frozen=True, slots=True)
class AuthServices:
    """Setup and authentication use cases used by the API."""

    authenticate: AuthenticateSession
    login: Login
    logout: Logout
    setup_status: GetSetupStatus
    initialize: InitializeInstance
    activate: ActivateAccount
    list_sessions: ListMySessions
    revoke_session: RevokeMySession
    change_password: ChangePassword
    update_profile: UpdateMyProfile
    general_limit: GeneralRateLimit
    oidc_start: StartSignIn
    oidc_callback: CompleteSignIn
    password_reset: PasswordResetAvailability
    request_password_reset: RequestPasswordReset
    complete_password_reset: CompletePasswordReset
    wizard: SetupWizard


@dataclass(frozen=True, slots=True)
class UserServices:
    list: ListUsers
    get: GetUser
    create: CreateUser
    update: UpdateUser
    delete: DeleteUser
    set_roles: SetUserRoles
    revoke_sessions: RevokeUserSessions
    reissue_activation: ReissueActivation
    send_invitation: SendInvitation
    list_identities: ListUserIdentities
    unlink_identity: UnlinkUserIdentity


@dataclass(frozen=True, slots=True)
class GroupServices:
    list: ListGroups
    get: GetGroup
    create: CreateGroup
    update: UpdateGroup
    delete: DeleteGroup
    set_members: SetGroupMembers
    set_roles: SetGroupRoles


@dataclass(frozen=True, slots=True)
class ProviderServices:
    list: ListProviders
    get: GetProvider
    create: CreateProvider
    update: UpdateProvider
    delete: DeleteProvider
    test: TestProvider
    list_models: ListModels
    create_model: CreateModel
    update_model: UpdateModel
    delete_model: DeleteModel
    get_billing: GetBilling
    set_billing: SetBilling
    delete_billing: DeleteBilling
    test_billing: TestBilling
    sync_billing: RequestBillingSync


@dataclass(frozen=True, slots=True)
class EmbeddingProfileServices:
    list: ListEmbeddingProfiles
    get: GetEmbeddingProfile
    create: CreateEmbeddingProfile
    update: UpdateEmbeddingProfile
    test: TestEmbeddingProfile
    vectors: GetProfileVectors
    delete_vectors: RequestVectorDeletion


@dataclass(frozen=True, slots=True)
class LocalModelServices:
    """The embedding model of new knowledge bases and the optional local one (ADR-043)."""

    providers: ListEmbeddingProviders
    choose: ChooseEmbeddingProvider
    get: GetLocalModel
    download: DownloadModel
    cancel: CancelModelDownload
    update: UpdateModelSettings
    load: LoadModel
    unload: UnloadModel
    test: CheckLocalModel
    delete: DeleteLocalModel


@dataclass(frozen=True, slots=True)
class EmbeddingMigrationServices:
    """Moving knowledge bases to another embedding profile (ADR-042)."""

    start: StartEmbeddingMigration
    list: ListEmbeddingMigrations
    get: GetEmbeddingMigration
    retry: RetryEmbeddingMigration
    cancel: CancelEmbeddingMigration


@dataclass(frozen=True, slots=True)
class KnowledgeServices:
    """Knowledge bases; access to each one is checked by the use cases."""

    list: ListKnowledgeBases
    get: GetKnowledgeBase
    create: CreateKnowledgeBase
    update: UpdateKnowledgeBase
    delete: DeleteKnowledgeBase
    access: GetKnowledgeBaseAccess
    replace_access: ReplaceKnowledgeBaseAccess
    retrieve: RetrieveChunks
    search: SearchKnowledgeBase
    migrations: EmbeddingMigrationServices


@dataclass(frozen=True, slots=True)
class AssistantServices:
    """Assistants; who may see or use one is decided by the use cases (ADR-005)."""

    list: ListAssistants
    get: GetAssistant
    create: CreateAssistant
    update: UpdateAssistant
    delete: DeleteAssistant


@dataclass(frozen=True, slots=True)
class ChatServices:
    send: SendMessage
    stop: StopGeneration
    #: Answers written apart from the connection that asked for them (ADR-039).
    background: BackgroundGenerations
    follow: FollowGeneration


@dataclass(frozen=True, slots=True)
class ConversationServices:
    """Conversations; each is private to its owner (API_CONTRACTS.md §2.13)."""

    list: ListConversations
    create: CreateConversation
    get: GetConversation
    rename: RenameConversation
    delete: DeleteConversation
    messages: ListMessages


@dataclass(frozen=True, slots=True)
class DocumentServices:
    """Documents; access to the knowledge base is checked by the use cases."""

    upload: UploadDocument
    list: ListDocuments
    get: GetDocument
    versions: ListDocumentVersions
    delete: DeleteDocument
    reindex: ReindexDocument
    reindex_knowledge_base: ReindexKnowledgeBase
    view: ViewSource
    original: OpenOriginalFile


@dataclass(frozen=True, slots=True)
class SourceServices:
    """External document sources (ADR-020); access is checked by the use cases."""

    list: ListDataSources
    get: GetDataSource
    create: CreateDataSource
    update: UpdateDataSource
    delete: DeleteDataSource
    disconnect: DisconnectDataSource
    start_oauth: StartOAuth
    complete_oauth: CompleteOAuth
    validate: ValidateDataSource
    browse: BrowseDataSource
    sync: RequestSync


@dataclass(frozen=True, slots=True)
class AuditServices:
    """The audit log, read only (``audit.read``, checked by the use cases)."""

    list: ListAuditEvents
    get: GetAuditEvent


@dataclass(frozen=True, slots=True)
class JobServices:
    """Background jobs (``jobs.read`` / ``jobs.manage``, checked by the use cases)."""

    list: ListJobs
    get: GetJob
    retry: RetryJob
    list_sync: ListSyncJobs
    get_sync: GetSyncJob
    cancel: CancelJob
    cancel_sync: CancelSyncJob


@dataclass(frozen=True, slots=True)
class UsageServices:
    """AI usage and costs (ADR-031): ``usage.read`` to read, ``providers.manage`` to change prices."""

    list_prices: ListPrices
    create_price: CreatePrice
    update_price: UpdatePrice
    recalculate: RequestRecalculation
    list_jobs: ListRecalculations
    get_job: GetRecalculation
    summary: GetUsageSummary
    timeseries: GetUsageTimeseries
    breakdown: GetUsageBreakdown
    events: ListUsageEvents
    export: ExportUsageEvents
    reconciliation: GetUsageReconciliation
    my_summary: GetUsageSummary
    my_timeseries: GetUsageTimeseries
    my_breakdown: GetUsageBreakdown
    my_limit: GetMyUsageLimit
    chat_limits: GetChatLimits
    list_limits: ListUsageLimits
    create_limit: CreateUsageLimit
    update_limit: UpdateUsageLimit
    delete_limit: DeleteUsageLimit
    notifications: NotificationServices


@dataclass(frozen=True, slots=True)
class NotificationServices:
    """One's own in-app notifications (ADR-031 §9)."""

    list: ListMyNotifications
    unread: CountUnreadNotifications
    read: MarkNotificationRead
    read_all: MarkAllNotificationsRead


@dataclass(frozen=True, slots=True)
class MailServices:
    get: GetMailSettings
    update: UpdateMailSettings
    test: CheckMailSettings


@dataclass(frozen=True, slots=True)
class ConnectorServices:
    """The OAuth clients of the connectors on the settings page (ADR-034 §2)."""

    list: ListConnectorSettings
    update: UpdateConnectorSettings
    delete: DeleteConnectorSettings


@dataclass(frozen=True, slots=True)
class AdminServices:
    """Administration use cases; each one checks the caller's permissions itself."""

    users: UserServices
    groups: GroupServices
    providers: ProviderServices
    embedding_profiles: EmbeddingProfileServices
    local_model: LocalModelServices
    roles: ListRoles
    permissions: ListPermissions
    instance_settings: GetInstanceSettings
    update_status: GetUpdateStatus
    mail: MailServices
    connectors: ConnectorServices


@dataclass(frozen=True, slots=True)
class Resources:
    """Process-wide resources owned by the application lifespan."""

    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    readiness: CheckReadiness
    auth: AuthServices
    admin: AdminServices
    knowledge: KnowledgeServices
    assistants: AssistantServices
    conversations: ConversationServices
    chat: ChatServices
    documents: DocumentServices
    sources: SourceServices
    job_admin: JobServices
    audit: AuditServices
    usage: UsageServices
    secrets: SecretVault
    http: SafeHttpClient
    storage: DocumentStorage
    jobs: CeleryJobQueue

    async def aclose(self) -> None:
        """Release connections. Each resource is closed even if another one fails to close. Answers still
        being written are interrupted first, while the database and Redis can still save them (ADR-039 §5)."""
        try:
            await self.chat.background.shutdown()
        except Exception:
            logger.exception("failed to interrupt running generations")
        try:
            self.jobs.close()
        except Exception:
            logger.exception("failed to close job queue")
        try:
            await self.http.aclose()
        except Exception:
            logger.exception("failed to close outbound http client")
        try:
            await self.storage.aclose()
        except Exception:
            logger.exception("failed to close document storage")
        try:
            await self.redis.aclose()
        except Exception:
            logger.exception("failed to close redis client")
        try:
            await self.engine.dispose()
        except Exception:
            logger.exception("failed to dispose database engine")


def create_parsers() -> ParserRegistry:
    """Plain text in-process; PDF, DOCX and XLSX in an isolated child process (worker-ingestion image)."""
    try:
        docling = f"docling/{importlib.metadata.version('docling')}"
    except importlib.metadata.PackageNotFoundError:
        docling = "docling/unavailable"  # the child reports parse_failed outside the ingestion image
    isolated = IsolatedParser(
        docling,
        frozenset({DocumentFormat.PDF, DocumentFormat.DOCX, DocumentFormat.XLSX}),
        scratch_dir=Path(tempfile.gettempdir()) / "plummy-parse",
    )
    return ParserRegistry([PlainTextParser(), isolated])


@asynccontextmanager
async def ingestion_runner(settings: Settings) -> AsyncIterator[RunIngestionJob]:
    """Extract phase for one task run (worker-ingestion): its own engine, the asyncpg pool belongs to the
    event loop of the run. Needs no secrets and no outbound network."""
    engine = create_engine(settings, application_name="plummy-worker-ingestion")
    jobs = CeleryJobQueue(settings)
    storage = create_storage(settings)
    try:
        yield RunIngestionJob(
            SqlAlchemyUnitOfWorkFactory(create_session_factory(engine)),
            storage,
            SystemClock(),
            create_parsers(),
            jobs,
        )
    finally:
        jobs.close()
        await storage.aclose()
        await engine.dispose()


@asynccontextmanager
async def indexing_runner(settings: Settings) -> AsyncIterator[RunIndexingJob]:
    """Index phase for one task run (the worker with egress): providers through ``SafeHttpClient``."""
    clock = SystemClock()
    vault = SecretVault(load_secret_cipher(settings), clock)
    policy = load_egress_policy(settings)
    engine = create_engine(settings, application_name="plummy-worker")
    session_factory = create_session_factory(engine)
    uow = SqlAlchemyUnitOfWorkFactory(session_factory)
    http = SafeHttpClient(policy, on_denied=EgressDenialAuditor(uow))
    jobs = CeleryJobQueue(settings)
    storage = create_storage(settings)
    try:
        yield RunIndexingJob(
            uow,
            storage,
            clock,
            chunker=StructuredChunker(),
            gateway=HttpProviderGateway(http, local=embedding_service(settings, http)),
            vault=vault,
            indexes=PgVectorIndexManager(engine),
            jobs=jobs,
            usage=SqlUsageRecorder(session_factory, clock),
            limits=UsageLimitGuard(uow, SqlUsageStats(session_factory, clock), clock),
        )
    finally:
        jobs.close()
        await storage.aclose()
        await http.aclose()
        await engine.dispose()


@asynccontextmanager
async def vector_index_runner(settings: Settings) -> AsyncIterator[EnsureVectorIndex]:
    engine = create_engine(settings, application_name="plummy-worker")
    try:
        yield EnsureVectorIndex(
            SqlAlchemyUnitOfWorkFactory(create_session_factory(engine)), PgVectorIndexManager(engine)
        )
    finally:
        await engine.dispose()


@asynccontextmanager
async def sync_runner(settings: Settings) -> AsyncIterator[RunSyncJob]:
    """One sync job (the worker on the ``connectors`` queue): the provider through ``SafeHttpClient``, the
    refresh token from the vault, the downloaded files into quarantine for the ingestion pipeline."""
    clock = SystemClock()
    vault = SecretVault(load_secret_cipher(settings), clock)
    policy = load_egress_policy(settings)
    engine = create_engine(settings, application_name="plummy-worker")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    http = SafeHttpClient(policy, on_denied=EgressDenialAuditor(uow))
    jobs = CeleryJobQueue(settings)
    storage = create_storage(settings)
    try:
        yield RunSyncJob(
            uow,
            storage,
            clock,
            vault,
            source_providers(settings, uow, vault, http, max_attempts=WORKER_CONNECTOR_ATTEMPTS),
            jobs,
            max_bytes=settings.upload_max_bytes,
        )
    finally:
        jobs.close()
        await storage.aclose()
        await http.aclose()
        await engine.dispose()


@asynccontextmanager
async def billing_sync_runner(settings: Settings) -> AsyncIterator[RunBillingSync]:
    """One billing sync (the worker on the ``connectors`` queue, ADR-031 §6): the admin key from the vault,
    the provider's billing API through ``SafeHttpClient`` with the ``billing`` purpose."""
    clock = SystemClock()
    vault = SecretVault(load_secret_cipher(settings), clock)
    engine = create_engine(settings, application_name="plummy-worker")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    http = SafeHttpClient(load_egress_policy(settings), on_denied=EgressDenialAuditor(uow))
    jobs = CeleryJobQueue(settings)
    try:
        yield RunBillingSync(uow, clock, vault, HttpBillingGateway(http), notifier=Notifier(clock, jobs))
    finally:
        jobs.close()
        await http.aclose()
        await engine.dispose()


@asynccontextmanager
async def update_check_runner(settings: Settings) -> AsyncIterator[CheckForUpdates]:
    """The release check (the worker on the ``maintenance`` queue, ADR-041 §7): GitHub through
    ``SafeHttpClient`` with the ``updates`` purpose, the result on Redis. Off: no client is even built."""
    redis = create_redis_client(settings)
    store = RedisUpdateStatusStore(redis)
    clock = SystemClock()
    if not settings.update_check_enabled:
        try:
            yield CheckForUpdates(_NoReleaseFeed(), store, clock, enabled=False)
        finally:
            await redis.aclose()
        return
    engine = create_engine(settings, application_name="plummy-worker")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    http = SafeHttpClient(load_egress_policy(settings), on_denied=EgressDenialAuditor(uow))
    try:
        yield CheckForUpdates(GitHubReleaseFeed(http), store, clock, enabled=True)
    finally:
        await http.aclose()
        await engine.dispose()
        await redis.aclose()


class _NoReleaseFeed:
    async def releases(self) -> Sequence[PublishedRelease]:  # pragma: no cover - never called when off
        raise RuntimeError("the release check is off")


@asynccontextmanager
async def mail_dispatcher(settings: Settings) -> AsyncIterator[DispatchMail]:
    """One outgoing message (``worker-mail``, ADR-028 §4): the relay in force (``SMTP_*`` or the database,
    the password from the vault), through the network policy."""
    engine = create_engine(settings, application_name="plummy-worker-mail")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    clock = SystemClock()
    try:
        vault = SecretVault(load_secret_cipher(settings), clock)
        mail = mail_configuration(settings, uow, vault, load_egress_policy(settings))
        sender = await mail.sender()
        reset = SendPasswordResetMail(
            uow,
            clock,
            sender,
            public_url=settings.public_url,
            password_login_enabled=settings.password_login_enabled,
        )
        setup_code = SendSetupCode(uow, clock, sender, max_attempts=MAIL_MAX_ATTEMPTS)
        notices = UserMailNotices(
            uow,
            clock,
            sender,
            ActivationLinks(settings.public_url, enabled=settings.password_login_enabled),
            public_url=settings.public_url,
        )

        async def password_reset(params: Mapping[str, str], attempt: int) -> str:
            return (await reset.execute(param(params, "email"), attempt=attempt)).value

        yield DispatchMail(
            {
                MailTemplate.PASSWORD_RESET: password_reset,
                MailTemplate.SETUP_CODE: setup_code.execute,
                MailTemplate.INVITATION: notices.invitation,
                MailTemplate.EMAIL_CHANGED: notices.email_changed,
                MailTemplate.USAGE_NOTICE: UsageMailNotices(uow, sender, public_url=settings.public_url).send,
            }
        )
    finally:
        await engine.dispose()


def local_model_spec(settings: Settings) -> LocalModelSpec:
    path = settings.embedding_model_spec_file  # refused in production by the settings
    return load_model_spec(path) if path is not None else BGE_M3


def embedding_service(settings: Settings, http: SafeHttpClient) -> EmbeddingServiceClient:
    return EmbeddingServiceClient(http, settings.embedding_service_url, local_model_spec(settings))


@asynccontextmanager
async def model_operation_runner(settings: Settings) -> AsyncIterator[RunModelOperation]:
    """Files of the local embedding model (the worker on the ``models`` queue, ADR-043 §4): Hugging Face with
    the ``models`` purpose, the embedding service with ``embedding``, both through ``SafeHttpClient``."""
    engine = create_engine(settings, application_name="plummy-worker")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    http = SafeHttpClient(load_egress_policy(settings), on_denied=EgressDenialAuditor(uow))
    jobs = CeleryJobQueue(settings)
    spec = local_model_spec(settings)
    try:
        yield RunModelOperation(
            uow,
            HubModelFiles(http, settings.embedding_models_path, spec),
            embedding_service(settings, http),
            jobs,
            SystemClock(),
            spec,
        )
    finally:
        jobs.close()
        await http.aclose()
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class MaintenanceServices:
    purge: PurgeDocument
    sweep_deleted: SweepDeletedDocuments
    requeue: RequeueJobs
    cleanup_quarantine: CleanupQuarantine
    sweep_chat: SweepChat
    schedule_syncs: ScheduleSyncs
    prune_versions: PruneDocumentVersions
    embedding_migrations: AdvanceEmbeddingMigration
    delete_vectors: DeleteProfileVectors
    resend_model_operation: ResendModelOperation
    usage_rollups: SqlUsageRollups
    usage_recalculate: RunRecalculation
    usage_resend: ResendRecalculations
    billing_schedule: ScheduleBillingSyncs
    usage_limits: CheckUsageLimits


@asynccontextmanager
async def maintenance_runner(settings: Settings) -> AsyncIterator[MaintenanceServices]:
    """Purge and the periodic sweeps for one task run (the worker on the ``maintenance`` queue)."""
    clock = SystemClock()
    storage = create_storage(settings)
    engine = create_engine(settings, application_name="plummy-worker")
    session_factory = create_session_factory(engine)
    uow = SqlAlchemyUnitOfWorkFactory(session_factory)
    jobs = CeleryJobQueue(settings)
    try:
        yield MaintenanceServices(
            purge=PurgeDocument(uow, storage, clock),
            sweep_deleted=SweepDeletedDocuments(uow, jobs, clock),
            requeue=RequeueJobs(uow, jobs, clock),
            cleanup_quarantine=CleanupQuarantine(storage, clock, ttl=settings.quarantine_ttl),
            sweep_chat=SweepChat(uow, clock, timeout_seconds=settings.chat_generation_timeout_seconds),
            schedule_syncs=ScheduleSyncs(uow, jobs, clock),
            prune_versions=PruneDocumentVersions(uow, storage, clock),
            embedding_migrations=AdvanceEmbeddingMigration(uow, jobs, clock),
            delete_vectors=DeleteProfileVectors(uow, PgVectorIndexManager(engine), jobs),
            resend_model_operation=ResendModelOperation(uow, jobs, clock, local_model_spec(settings)),
            usage_rollups=SqlUsageRollups(session_factory, clock),
            usage_recalculate=RunRecalculation(uow, SqlUsageCosts(session_factory, clock), clock),
            usage_resend=ResendRecalculations(uow, jobs, clock),
            billing_schedule=ScheduleBillingSyncs(uow, jobs, clock),
            usage_limits=CheckUsageLimits(
                uow, SqlUsageStats(session_factory, clock), clock, Notifier(clock, jobs)
            ),
        )
    finally:
        jobs.close()
        await storage.aclose()
        await engine.dispose()


DocumentStorage = LocalFileStorage | S3Storage


def create_storage(settings: Settings) -> DocumentStorage:
    """Document storage (ARCHITECTURE.md §8.5): a local directory or an S3-compatible bucket (ADR-022)."""
    if settings.storage_backend is not StorageBackend.S3:
        return LocalFileStorage(settings.storage_path)
    policy = load_egress_policy(settings)
    endpoint, bucket, credentials = _s3_settings(settings, policy)
    return S3Storage(
        SafeHttpClient(policy),
        endpoint_url=endpoint,
        bucket=bucket,
        region=settings.s3_region,
        prefix=settings.s3_prefix,
        credentials=credentials,
    )


def check_storage_configuration(settings: Settings) -> None:
    """Startup check (``python -m plummy.check_config``): the S3 endpoint passes the egress policy."""
    if settings.storage_backend is StorageBackend.S3:
        _s3_settings(settings, load_egress_policy(settings))


def _s3_settings(settings: Settings, policy: EgressPolicy) -> tuple[str, str, Credentials]:
    """The S3 endpoint must pass the egress policy (purpose ``storage``); otherwise the process stops."""
    endpoint, bucket = settings.s3_endpoint_url, settings.s3_bucket
    access_key, secret = settings.s3_access_key_id, settings.s3_secret_access_key
    if endpoint is None or bucket is None or access_key is None or secret is None:  # Settings checks them
        raise ConfigurationError("STORAGE_BACKEND=s3 requires the S3_* settings")
    try:
        policy.check_url(endpoint, EgressPurpose.STORAGE, None)
    except EgressDeniedError as exc:
        raise ConfigurationError(
            f"S3_ENDPOINT_URL is not reachable under the network policy ({exc.reason.value}): plain http and "
            'internal addresses need a [[network.allowlist]] entry with purposes = ["storage"]'
        ) from None
    return endpoint, bucket, Credentials(access_key, secret.get_secret_value())


def storage_check(storage: DocumentStorage) -> StorageCheck | S3StorageCheck:
    return S3StorageCheck(storage) if isinstance(storage, S3Storage) else StorageCheck(storage)


def session_policy(settings: Settings) -> SessionPolicy:
    return SessionPolicy(idle_ttl=settings.session_idle_ttl, absolute_ttl=settings.session_absolute_ttl)


def load_secret_cipher(settings: Settings) -> AesGcmSecretCipher | None:
    """The key ring is read once per process; an invalid one stops the API, worker and CLI (ADR-016 §2)."""
    if settings.secrets_keyring_file is None:
        return None
    try:
        return AesGcmSecretCipher(load_keyring(settings.secrets_keyring_file))
    except KeyRingError as exc:
        raise ConfigurationError(f"Invalid configuration: SECRETS_KEYRING_FILE: {exc}") from None


def _platform_addresses(settings: Settings) -> list[tuple[str, IPAddress]]:
    """Addresses of PostgreSQL and Redis, which an allowlist CIDR must never include (ADR-007 §3)."""
    services = {
        "PostgreSQL": urlsplit(settings.database_url.get_secret_value()).hostname,
        "Redis": urlsplit(settings.redis_url.get_secret_value()).hostname,
    }
    addresses: list[tuple[str, IPAddress]] = []
    for service, host in services.items():
        if not host:
            continue
        literal = parse_ip(host)
        if literal is not None:
            addresses.append((service, literal))
            continue
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            logger.warning("cannot resolve %s host to check the network allowlist", service)
            continue
        for info in infos:
            address = parse_ip(str(info[4][0]).split("%", 1)[0])
            if address is not None:
                addresses.append((service, address))
    return addresses


def load_config(settings: Settings) -> InstanceConfig:
    """CONFIG_FILE; replacement provider endpoints are refused in production (ADR-020 §2, ADR-021 §2)."""
    config = load_instance_config(settings.config_file)
    sections = (
        ("google_drive", config.google_drive),
        ("microsoft_365", config.microsoft_365),
        ("yandex_disk", config.yandex_disk),
    )
    for name, section in sections:
        if settings.is_production and section is not None:
            raise ConfigurationError(
                f"Invalid configuration: CONFIG_FILE: [connectors.{name}] "
                "is not allowed when APP_ENV=production"
            )
    return config


def server_oauth_clients(settings: Settings) -> dict[DataSourceType, OAuthClientConfig]:
    """OAuth clients of the server configuration (``GOOGLE_OAUTH_*``, ``MICROSOFT_OAUTH_*``): they win over
    the settings page for their type (ADR-034 §1)."""
    clients: dict[DataSourceType, OAuthClientConfig] = {}
    if settings.google_oauth_client_id is not None and settings.google_oauth_client_secret is not None:
        clients[DataSourceType.GOOGLE_DRIVE] = OAuthClientConfig(
            source_type=DataSourceType.GOOGLE_DRIVE,
            client_id=settings.google_oauth_client_id,
            client_secret=SecretValue(settings.google_oauth_client_secret.get_secret_value()),
        )
    if (
        settings.microsoft_oauth_tenant_id is not None
        and settings.microsoft_oauth_client_id is not None
        and settings.microsoft_oauth_client_secret is not None
    ):
        clients[DataSourceType.MICROSOFT_365] = OAuthClientConfig(
            source_type=DataSourceType.MICROSOFT_365,
            client_id=settings.microsoft_oauth_client_id,
            client_secret=SecretValue(settings.microsoft_oauth_client_secret.get_secret_value()),
            tenant_id=settings.microsoft_oauth_tenant_id,
        )
    return clients


def code_redirect_uris(settings: Settings) -> dict[DataSourceType, str]:
    """Providers whose app shows the authorization code on its own page instead of redirecting to our
    callback (Yandex apps for API access, ADR-040 §1a)."""
    return {
        DataSourceType.YANDEX_DISK: YandexEndpoints.from_config(load_config(settings).yandex_disk).code_url
    }


def source_providers(
    settings: Settings,
    uow: UnitOfWorkFactory,
    vault: SecretVault,
    http: SafeHttpClient,
    *,
    max_attempts: int,
) -> SourceProviderRegistry:
    """The OAuth clients and connectors of external sources, resolved on every call (ADR-034);
    ``max_attempts`` per provider request (few in the API process)."""
    config = load_config(settings)
    factory = HttpSourceProviderFactory(
        http,
        google_drive=config.google_drive,
        microsoft_365=config.microsoft_365,
        yandex_disk=config.yandex_disk,
        max_attempts=max_attempts,
    )
    return SourceProviderRegistry(
        uow,
        vault,
        factory,
        server=server_oauth_clients(settings),
        public_url_configured=settings.public_url is not None,
    )


def identity_provider(settings: Settings, http: SafeHttpClient) -> OidcClient | None:
    """The OpenID Connect client of the sign-in (ADR-026), or ``None`` when it is not configured."""
    if (
        not settings.oidc_configured
        or settings.oidc_issuer is None
        or settings.oidc_client_id is None
        or settings.oidc_client_secret is None
    ):
        return None
    return OidcClient(
        http,
        issuer=settings.oidc_issuer,
        client_id=settings.oidc_client_id,
        client_secret=SecretValue(settings.oidc_client_secret.get_secret_value()),
        scopes=settings.oidc_scopes,
        allow_http=not settings.is_production,
    )


async def check_identity_provider(settings: Settings) -> ProviderMetadata | None:
    """Discovery of the configured identity provider through the network policy (``plummy.cli oidc check``);
    ``None`` when OIDC is not configured. Raises :class:`IdentityProviderError` with a fixed reason."""
    http = SafeHttpClient(load_egress_policy(settings))
    try:
        client = identity_provider(settings, http)
        return await client.metadata() if client is not None else None
    finally:
        await http.aclose()


def server_relay(settings: Settings) -> RelayConfig | None:
    """``SMTP_*`` of the server configuration (ADR-027 §1); when set, it wins over the database (ADR-028)."""
    if settings.smtp_host is None or settings.smtp_from is None:
        return None
    password = settings.smtp_password
    return RelayConfig(
        source=MailSettingsSource.SERVER,
        host=settings.smtp_host,
        port=settings.smtp_effective_port,
        security=MailSecurity(settings.smtp_security.value),
        sender=settings.smtp_from,
        username=settings.smtp_username,
        password=SecretValue(password.get_secret_value()) if password is not None else None,
    )


def smtp_sender_factory(
    settings: Settings, uow: UnitOfWorkFactory | None, policy: EgressPolicy
) -> SmtpMailSenderFactory:
    return SmtpMailSenderFactory(
        policy,
        local_hostname=urlsplit(settings.public_url or "").hostname or "localhost",
        ca_file=settings.smtp_ca_file,
        on_denied=EgressDenialAuditor(uow) if uow is not None else None,
    )


def mail_configuration(
    settings: Settings, uow: UnitOfWorkFactory, vault: SecretVault, policy: EgressPolicy
) -> MailConfiguration:
    """The relay of this instance, wherever it is configured; connections follow the network policy."""
    return MailConfiguration(
        uow,
        vault,
        smtp_sender_factory(settings, uow, policy),
        server=server_relay(settings),
        public_url=settings.public_url,
    )


async def check_mail(settings: Settings, send_to: str | None = None) -> bool:
    """``plummy.cli mail check``: connect, TLS and authentication with the settings in force (``SMTP_*`` or
    the database), optionally a test message. ``False`` when mail is not configured; raises
    :class:`MailDeliveryError` with a fixed reason."""
    engine = create_engine(settings, application_name="plummy-cli")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    try:
        policy = load_egress_policy(settings)
        vault = SecretVault(load_secret_cipher(settings), SystemClock())
        relay = await mail_configuration(settings, uow, vault, policy).relay()
        if relay is None:
            return False
        sender = smtp_sender_factory(settings, None, policy).create(relay)
        if send_to is None:
            await sender.check()
        else:
            await sender.send(
                OutgoingMail(
                    to=send_to,
                    subject="PlummyKnowledge test message",
                    text="This test message was sent by `plummy.cli mail check`. Outgoing mail works.\n",
                )
            )
        return True
    finally:
        await engine.dispose()


def oidc_policy(settings: Settings) -> OidcPolicy | None:
    if settings.oidc_issuer is None or settings.oidc_redirect_uri is None or not settings.oidc_configured:
        return None
    return OidcPolicy(
        issuer=settings.oidc_issuer,
        redirect_uri=settings.oidc_redirect_uri,
        provisioning=settings.oidc_provisioning,
        allowed_email_domains=frozenset(settings.oidc_allowed_email_domains),
    )


def load_egress_policy(settings: Settings) -> EgressPolicy:
    """The outbound network policy from CONFIG_FILE; an invalid file stops the process (ADR-007)."""
    config = load_config(settings)
    service = _embedding_service_entry(settings)
    needs_platform_check = service is not None or any(entry.allowed_cidrs for entry in config.allowlist)
    policy = build_egress_policy(config, _platform_addresses(settings) if needs_platform_check else ())
    return policy if service is None else replace(policy, allowlist=(*policy.allowlist, service))


PRIVATE_NETWORKS: Final = tuple(
    ip_network(text) for text in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def _embedding_service_entry(settings: Settings) -> AllowlistEntry | None:
    """The way to the embedding service of this installation (ADR-043 §7), so CONFIG_FILE needs no change: one
    URL, one purpose, one provider type. Production names its address (EMBEDDING_SERVICE_CIDR); elsewhere the
    Docker network has no fixed one, and PostgreSQL and Redis stay forbidden by the policy."""
    if settings.embedding_service_url is None:
        return None
    try:
        url = parse_egress_url(settings.embedding_service_url)
    except EgressDeniedError as exc:
        raise ConfigurationError(f"Invalid configuration: EMBEDDING_SERVICE_URL: {exc}") from None
    cidr = settings.embedding_service_cidr
    return AllowlistEntry(
        name="embedding-service",
        url=url,
        purposes=frozenset({EgressPurpose.EMBEDDING}),
        provider_types=frozenset({EMBEDDING_SERVICE_PROVIDER}),
        allowed_cidrs=(ip_network(cidr),) if cidr is not None else PRIVATE_NETWORKS,
    )


def instance_settings_view(
    settings: Settings, cipher: SecretCipher | None, policy: EgressPolicy | None = None
) -> InstanceSettingsView:
    return InstanceSettingsView(
        app_env=settings.app_env.value,
        public_url=settings.public_url,
        setup_mode=settings.setup_mode.value,
        session_idle_ttl=settings.session_idle_ttl,
        session_absolute_ttl=settings.session_absolute_ttl,
        session_cookie_secure=settings.session_cookie_secure,
        api_docs_enabled=settings.docs_enabled,
        secrets=SecretsSettingsView(
            configured=cipher is not None,
            primary_key_id=cipher.primary_key_id if cipher else None,
            keys=len(cipher.key_ids) if cipher else 0,
        ),
        google_drive_configured=settings.google_drive_configured,
        microsoft_365_configured=settings.microsoft_365_configured,
        oauth_redirect_uri=settings.oauth_redirect_uri,
        yandex_disk_redirect_uri=(
            code_redirect_uris(settings)[DataSourceType.YANDEX_DISK] if settings.oauth_redirect_uri else None
        ),
        password_login_enabled=settings.password_login_enabled,
        oidc=OidcSettingsView(
            enabled=settings.oidc_configured,
            issuer=settings.oidc_issuer,
            display_name=settings.oidc_display_name,
            provisioning=settings.oidc_provisioning.value,
            allowed_email_domains=tuple(settings.oidc_allowed_email_domains),
            redirect_uri=settings.oidc_redirect_uri,
            client_secret_configured=settings.oidc_client_secret is not None,
        ),
        smtp=SmtpSettingsView(
            configured=settings.smtp_configured,
            host=settings.smtp_host,
            port=settings.smtp_effective_port if settings.smtp_host is not None else None,
            security=settings.smtp_security.value if settings.smtp_host is not None else None,
            sender=settings.smtp_from,
            auth_configured=settings.smtp_password is not None,
        ),
        network_allowlist=tuple(
            AllowlistEntryView(
                name=entry.name,
                url=entry.url.origin + entry.path_prefix,
                purposes=tuple(sorted(purpose.value for purpose in entry.purposes)),
                provider_types=tuple(sorted(entry.provider_types))
                if entry.provider_types is not None
                else None,
                allowed_cidrs=tuple(str(network) for network in entry.allowed_cidrs),
            )
            for entry in (policy.allowlist if policy else ())
        ),
    )


def build_resources(
    settings: Settings,
    *,
    password_hasher: PasswordHasher | None = None,
    clock: Clock | None = None,
    job_namespace: str = DEFAULT_NAMESPACE,
) -> Resources:
    """Create clients without connecting; connectivity is verified by readiness checks."""
    cipher = load_secret_cipher(settings)
    egress_policy = load_egress_policy(settings)
    expected_heads = get_expected_heads()
    engine = create_engine(settings)
    redis = create_redis_client(settings)
    storage = create_storage(settings)
    jobs = CeleryJobQueue(settings, namespace=job_namespace)
    readiness = CheckReadiness(
        [
            DatabaseCheck(engine),
            MigrationsCheck(engine, expected_heads),
            RedisCheck(redis),
            SecretsCheck(engine, cipher.key_ids if cipher else frozenset()),
            storage_check(storage),
        ]
    )
    session_factory = create_session_factory(engine)
    uow = SqlAlchemyUnitOfWorkFactory(session_factory)
    clock = clock or SystemClock()
    hasher = password_hasher or Argon2PasswordHasher()
    limiter = RedisRateLimiter(redis)
    throttle = AttemptThrottle(limiter)
    vault = SecretVault(cipher, clock)
    http = SafeHttpClient(egress_policy, on_denied=EgressDenialAuditor(uow))
    local_runtime = embedding_service(settings, http)
    gateway = HttpProviderGateway(http, local=local_runtime)
    local_models = LocalModels(uow, local_runtime, local_model_spec(settings))
    usage = SqlUsageRecorder(session_factory, clock)
    stats = SqlUsageStats(session_factory, clock)
    limits = UsageLimitGuard(uow, stats, clock)
    retrieve = RetrieveChunks(uow, gateway, vault, usage, limits=limits)
    generation_control = RedisGenerationControl(redis)
    providers = source_providers(settings, uow, vault, http, max_attempts=API_CONNECTOR_ATTEMPTS)
    connector_settings = ConnectorSettingsService(
        uow, providers, settings.oauth_redirect_uri, code_redirect_uris(settings)
    )
    oauth_states = RedisOAuthStateStore(redis)
    redirect_uri = settings.oauth_redirect_uri
    chat_timeout = settings.chat_generation_timeout_seconds
    chat_events = RedisChatEventLog(redis)
    live_runs = LiveRuns(clock, timeout_seconds=chat_timeout)
    policy = session_policy(settings)
    issuer = SessionIssuer(policy)
    web_setup_enabled = settings.setup_mode is SetupMode.WEB
    identity = identity_provider(settings, http)
    sign_in_policy = oidc_policy(settings)
    sign_in_states = RedisSignInStateStore(redis)
    mail = mail_configuration(settings, uow, vault, egress_policy)
    mailer = UserMailer(mail, jobs)
    reset = PasswordResetAvailability(
        mail_configured=mail, password_login_enabled=settings.password_login_enabled
    )
    auth = AuthServices(
        authenticate=AuthenticateSession(uow, clock, policy),
        login=Login(
            uow, clock, hasher, throttle, issuer, password_login_enabled=settings.password_login_enabled
        ),
        logout=Logout(uow, clock),
        setup_status=GetSetupStatus(uow, web_setup_enabled=web_setup_enabled),
        initialize=InitializeInstance(
            uow, clock, hasher, throttle, issuer, web_setup_enabled=web_setup_enabled
        ),
        activate=ActivateAccount(
            uow, clock, hasher, throttle, issuer, password_login_enabled=settings.password_login_enabled
        ),
        list_sessions=ListMySessions(uow, clock, issuer),
        revoke_session=RevokeMySession(uow, clock),
        change_password=ChangePassword(uow, clock, hasher, throttle, issuer),
        update_profile=UpdateMyProfile(uow, clock),
        general_limit=GeneralRateLimit(limiter, per_minute=settings.rate_limit_general_per_minute),
        oidc_start=StartSignIn(identity, sign_in_policy, sign_in_states, throttle, clock),
        oidc_callback=CompleteSignIn(uow, clock, identity, sign_in_policy, sign_in_states, throttle, issuer),
        password_reset=reset,
        request_password_reset=RequestPasswordReset(reset, throttle, jobs),
        complete_password_reset=CompletePasswordReset(uow, clock, hasher, throttle, reset),
        wizard=SetupWizard(
            uow,
            clock,
            hasher,
            throttle,
            issuer,
            vault,
            mail,
            jobs,
            web_setup_enabled=web_setup_enabled,
        ),
    )
    links = ActivationLinks(settings.public_url, enabled=settings.password_login_enabled)
    admin = AdminServices(
        users=UserServices(
            list=ListUsers(uow),
            get=GetUser(uow),
            create=CreateUser(uow, clock, links, mailer),
            update=UpdateUser(uow, clock, mailer),
            delete=DeleteUser(uow, clock),
            set_roles=SetUserRoles(uow),
            revoke_sessions=RevokeUserSessions(uow, clock),
            reissue_activation=ReissueActivation(uow, clock, links),
            send_invitation=SendInvitation(uow, links, mailer),
            list_identities=ListUserIdentities(uow),
            unlink_identity=UnlinkUserIdentity(uow, clock),
        ),
        groups=GroupServices(
            list=ListGroups(uow),
            get=GetGroup(uow),
            create=CreateGroup(uow, clock),
            update=UpdateGroup(uow, clock),
            delete=DeleteGroup(uow, clock),
            set_members=SetGroupMembers(uow),
            set_roles=SetGroupRoles(uow),
        ),
        providers=ProviderServices(
            list=ListProviders(uow),
            get=GetProvider(uow),
            create=CreateProvider(uow, clock, vault, gateway),
            update=UpdateProvider(uow, clock, vault, gateway),
            delete=DeleteProvider(uow, clock),
            test=TestProvider(uow, clock, vault, gateway, limiter),
            list_models=ListModels(uow),
            create_model=CreateModel(uow, clock),
            update_model=UpdateModel(uow, clock),
            delete_model=DeleteModel(uow),
            get_billing=GetBilling(uow),
            set_billing=SetBilling(uow, clock, vault),
            delete_billing=DeleteBilling(uow),
            test_billing=TestBilling(uow, clock, vault, HttpBillingGateway(http), limiter),
            sync_billing=RequestBillingSync(uow, jobs, limiter),
        ),
        embedding_profiles=EmbeddingProfileServices(
            list=ListEmbeddingProfiles(uow),
            get=GetEmbeddingProfile(uow),
            create=CreateEmbeddingProfile(uow, clock),
            update=UpdateEmbeddingProfile(uow, clock),
            test=TestEmbeddingProfile(uow, clock, vault, gateway, limiter, usage),
            vectors=GetProfileVectors(uow),
            delete_vectors=RequestVectorDeletion(uow, jobs),
        ),
        local_model=LocalModelServices(
            providers=ListEmbeddingProviders(local_models),
            choose=ChooseEmbeddingProvider(local_models, jobs, clock),
            get=GetLocalModel(local_models),
            download=DownloadModel(local_models, jobs),
            cancel=CancelModelDownload(local_models, jobs),
            update=UpdateModelSettings(local_models),
            load=LoadModel(local_models),
            unload=UnloadModel(local_models),
            test=CheckLocalModel(local_models, limiter),
            delete=DeleteLocalModel(local_models, jobs),
        ),
        roles=ListRoles(uow),
        permissions=ListPermissions(uow),
        instance_settings=GetInstanceSettings(
            instance_settings_view(settings, cipher, egress_policy), providers
        ),
        update_status=GetUpdateStatus(
            RedisUpdateStatusStore(redis),
            current_version=get_version(),
            enabled=settings.update_check_enabled,
        ),
        mail=MailServices(
            get=GetMailSettings(mail),
            update=UpdateMailSettings(uow, clock, vault, hasher, throttle, mail),
            test=CheckMailSettings(uow, clock, throttle, mail),
        ),
        connectors=ConnectorServices(
            list=ListConnectorSettings(connector_settings),
            update=UpdateConnectorSettings(uow, clock, vault, hasher, throttle, connector_settings),
            delete=DeleteConnectorSettings(uow, clock, hasher, throttle, connector_settings),
        ),
    )
    return Resources(
        engine=engine,
        session_factory=session_factory,
        redis=redis,
        readiness=readiness,
        auth=auth,
        admin=admin,
        knowledge=KnowledgeServices(
            list=ListKnowledgeBases(uow),
            get=GetKnowledgeBase(uow),
            create=CreateKnowledgeBase(uow, clock, jobs),
            update=UpdateKnowledgeBase(uow, clock),
            delete=DeleteKnowledgeBase(uow, jobs, clock, vault, providers),
            access=GetKnowledgeBaseAccess(uow),
            replace_access=ReplaceKnowledgeBaseAccess(uow, clock),
            retrieve=retrieve,
            search=SearchKnowledgeBase(uow, retrieve, limiter),
            migrations=EmbeddingMigrationServices(
                start=StartEmbeddingMigration(uow, jobs, limiter, clock),
                list=ListEmbeddingMigrations(uow),
                get=GetEmbeddingMigration(uow),
                retry=RetryEmbeddingMigration(uow, jobs, limiter),
                cancel=CancelEmbeddingMigration(uow, clock),
            ),
        ),
        assistants=AssistantServices(
            list=ListAssistants(uow),
            get=GetAssistant(uow),
            create=CreateAssistant(uow, clock),
            update=UpdateAssistant(uow, clock),
            delete=DeleteAssistant(uow, clock),
        ),
        conversations=ConversationServices(
            list=ListConversations(uow, live_runs),
            create=CreateConversation(uow, clock),
            get=GetConversation(uow, live_runs),
            rename=RenameConversation(uow, clock, live_runs),
            delete=DeleteConversation(uow, clock),
            messages=ListMessages(uow),
        ),
        chat=ChatServices(
            send=SendMessage(
                uow,
                retrieve,
                gateway,
                vault,
                limiter,
                generation_control,
                clock,
                timeout_seconds=chat_timeout,
                instance_generations=settings.chat_max_concurrent_generations,
                usage=usage,
                limits=limits,
            ),
            stop=StopGeneration(uow, generation_control, timeout_seconds=chat_timeout),
            background=BackgroundGenerations(chat_events),
            follow=FollowGeneration(uow, chat_events, timeout_seconds=chat_timeout),
        ),
        documents=DocumentServices(
            upload=UploadDocument(uow, storage, jobs, limiter, clock, max_bytes=settings.upload_max_bytes),
            list=ListDocuments(uow),
            get=GetDocument(uow),
            versions=ListDocumentVersions(uow),
            delete=DeleteDocument(uow, jobs, clock),
            reindex=ReindexDocument(uow, jobs, limiter, clock),
            reindex_knowledge_base=ReindexKnowledgeBase(uow, jobs, limiter, clock),
            view=ViewSource(uow),
            original=OpenOriginalFile(uow, storage),
        ),
        sources=SourceServices(
            list=ListDataSources(uow),
            get=GetDataSource(uow),
            create=CreateDataSource(uow, clock, providers),
            update=UpdateDataSource(uow, clock, vault, providers, jobs),
            delete=DeleteDataSource(uow, jobs, clock, vault, providers),
            disconnect=DisconnectDataSource(uow, clock, vault, providers),
            start_oauth=StartOAuth(uow, oauth_states, providers, redirect_uri, clock),
            complete_oauth=CompleteOAuth(uow, clock, vault, oauth_states, providers, redirect_uri, jobs),
            validate=ValidateDataSource(uow, clock, vault, providers, limiter),
            browse=BrowseDataSource(uow, clock, vault, providers),
            sync=RequestSync(uow, jobs, limiter, clock),
        ),
        job_admin=JobServices(
            list=ListJobs(uow),
            get=GetJob(uow),
            retry=RetryJob(uow, jobs, limiter, clock),
            list_sync=ListSyncJobs(uow),
            get_sync=GetSyncJob(uow),
            cancel=CancelJob(uow, clock),
            cancel_sync=CancelSyncJob(uow, clock),
        ),
        audit=AuditServices(list=ListAuditEvents(uow), get=GetAuditEvent(uow)),
        usage=UsageServices(
            list_prices=ListPrices(uow, clock),
            create_price=CreatePrice(uow, clock),
            update_price=UpdatePrice(uow, clock),
            recalculate=RequestRecalculation(uow, jobs, clock),
            list_jobs=ListRecalculations(uow),
            get_job=GetRecalculation(uow),
            summary=GetUsageSummary(uow, stats, clock),
            timeseries=GetUsageTimeseries(uow, stats, clock),
            breakdown=GetUsageBreakdown(uow, stats, clock),
            events=ListUsageEvents(stats, clock),
            export=ExportUsageEvents(uow, stats, clock, limiter),
            reconciliation=GetUsageReconciliation(uow, stats, clock),
            my_summary=GetUsageSummary(uow, stats, clock, personal=True),
            my_timeseries=GetUsageTimeseries(uow, stats, clock, personal=True),
            my_breakdown=GetUsageBreakdown(uow, stats, clock, personal=True),
            my_limit=GetMyUsageLimit(uow, stats, clock),
            chat_limits=GetChatLimits(uow, stats, clock),
            list_limits=ListUsageLimits(uow, stats, clock),
            create_limit=CreateUsageLimit(uow, stats, clock),
            update_limit=UpdateUsageLimit(uow, stats, clock),
            delete_limit=DeleteUsageLimit(uow),
            notifications=NotificationServices(
                list=ListMyNotifications(uow),
                unread=CountUnreadNotifications(uow),
                read=MarkNotificationRead(uow, clock),
                read_all=MarkAllNotificationsRead(uow, clock),
            ),
        ),
        secrets=vault,
        http=http,
        storage=storage,
        jobs=jobs,
    )


@dataclass(frozen=True, slots=True)
class EvaluationServices:
    """``python -m plummy.cli eval``: the full application resources (database, Redis, job queue, providers),
    because the run goes through upload, the workers and retrieval exactly like the web application."""

    resources: Resources
    uow: SqlAlchemyUnitOfWorkFactory
    clock: Clock
    run: RunRetrievalEvaluation

    async def aclose(self) -> None:
        await self.resources.aclose()


class RestoreTask(StrEnum):
    EXPORT_DELETIONS = "export-deletions"
    REAPPLY_DELETIONS = "reapply-deletions"
    OBJECTS = "objects"
    PRUNE_AUDIT = "prune-audit"
    PRUNE_USAGE = "prune-usage"


@dataclass(frozen=True, slots=True)
class RestoreServices:
    """``python -m plummy.cli maintenance`` (ADR-023 §6), built for one task. Exporting deletions needs only
    the database (it runs on the source instance before a restore); objects need only the storage;
    reapplying deletions uses the application's resources: the job queue for purges, the key ring and the
    OAuth clients to drop and revoke credentials."""

    export_deletions: ExportDeletions | None = None
    reapply_deletions: ReapplyDeletions | None = None
    export_objects: ExportObjects | None = None
    import_objects: ImportObjects | None = None
    prune_audit: PruneAuditLog | None = None
    prune_usage: PruneUsage | None = None
    engine: AsyncEngine | None = None
    storage: DocumentStorage | None = None
    resources: Resources | None = None

    async def aclose(self) -> None:
        if self.resources is not None:
            await self.resources.aclose()
        if self.engine is not None:
            await self.engine.dispose()
        if self.storage is not None:
            await self.storage.aclose()


def build_restore_services(settings: Settings, *, task: RestoreTask) -> RestoreServices:
    clock = SystemClock()
    if task is RestoreTask.EXPORT_DELETIONS:
        engine = create_engine(settings, application_name="plummy-maintenance")
        uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
        return RestoreServices(export_deletions=ExportDeletions(uow, clock), engine=engine)
    if task is RestoreTask.PRUNE_AUDIT:
        engine = create_engine(settings, application_name="plummy-maintenance")
        uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
        return RestoreServices(prune_audit=PruneAuditLog(uow, clock), engine=engine)
    if task is RestoreTask.PRUNE_USAGE:
        engine = create_engine(settings, application_name="plummy-maintenance")
        session_factory = create_session_factory(engine)
        uow = SqlAlchemyUnitOfWorkFactory(session_factory)
        return RestoreServices(
            prune_usage=PruneUsage(uow, SqlUsageRetention(session_factory, clock)), engine=engine
        )
    if task is RestoreTask.OBJECTS:
        storage = create_storage(settings)
        return RestoreServices(
            export_objects=ExportObjects(storage), import_objects=ImportObjects(storage), storage=storage
        )
    resources = build_resources(settings)
    uow = SqlAlchemyUnitOfWorkFactory(resources.session_factory)
    providers = source_providers(
        settings, uow, resources.secrets, resources.http, max_attempts=API_CONNECTOR_ATTEMPTS
    )
    return RestoreServices(
        reapply_deletions=ReapplyDeletions(uow, resources.jobs, clock, resources.secrets, providers),
        resources=resources,
    )


def build_evaluation_services(settings: Settings) -> EvaluationServices:
    resources = build_resources(settings)
    uow = SqlAlchemyUnitOfWorkFactory(resources.session_factory)
    clock = SystemClock()
    run = RunRetrievalEvaluation(
        uow, resources.knowledge.create, resources.documents.upload, resources.knowledge.retrieve, clock
    )
    return EvaluationServices(resources=resources, uow=uow, clock=clock, run=run)


@dataclass(frozen=True, slots=True)
class CliServices:
    """Server-side administration (``python -m plummy.cli``). Needs only PostgreSQL, not Redis."""

    engine: AsyncEngine
    setup_status: GetSetupStatus
    issue_bootstrap_token: IssueBootstrapToken
    create_administrator: CreateAdministrator
    reset_password: ResetPassword
    token_location: str
    public_url: str | None
    secrets_status: GetSecretsStatus
    rotate_secrets: RotateSecrets | None
    record_installed_version: RecordInstalledVersion

    async def aclose(self) -> None:
        await self.engine.dispose()


def build_cli_services(
    settings: Settings, *, password_hasher: PasswordHasher | None = None, clock: Clock | None = None
) -> CliServices:
    cipher = load_secret_cipher(settings)
    engine = create_engine(settings, application_name="plummy-cli")
    uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    clock = clock or SystemClock()
    hasher = password_hasher or Argon2PasswordHasher()
    store = FileBootstrapTokenStore(settings.bootstrap_dir)
    return CliServices(
        engine=engine,
        setup_status=GetSetupStatus(uow, web_setup_enabled=settings.setup_mode is SetupMode.WEB),
        issue_bootstrap_token=IssueBootstrapToken(uow, clock, store, ttl=settings.bootstrap_token_ttl),
        create_administrator=CreateAdministrator(uow, clock, hasher, store),
        reset_password=ResetPassword(uow, clock, hasher),
        token_location=store.location,
        public_url=settings.public_url,
        secrets_status=GetSecretsStatus(uow, cipher),
        rotate_secrets=RotateSecrets(uow, cipher, clock) if cipher is not None else None,
        record_installed_version=RecordInstalledVersion(uow, clock),
    )

"""SQLAlchemy implementation of the repositories and the unit of work (application/ports.py)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from types import TracebackType
from typing import Any, Self
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    union,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from plummy.application.ingestion.chunking import ChunkDraft
from plummy.application.notifications import NotificationRepository
from plummy.application.pagination import Page, PageRequest, escape_like
from plummy.application.ports import (
    ActivationRecord,
    ActivationTokenRepository,
    ApplicationSettingsRepository,
    AssistantRepository,
    AuditLabels,
    AuditLog,
    AuditQuery,
    AuditUserLabel,
    ChunkNeighbourhood,
    ChunkRepository,
    ChunkSearch,
    ChunkToEmbed,
    ConnectorSettingsRepository,
    ConversationRepository,
    DataSourceRepository,
    DocumentQuery,
    DocumentRepository,
    EmbeddingMigrationRepository,
    EmbeddingOption,
    EmbeddingProfileRepository,
    EncryptedSecret,
    GenerationRunRepository,
    GroupRepository,
    IdentityRepository,
    IndexingStats,
    IngestionJobRepository,
    InstanceStateRepository,
    JobQuery,
    KnowledgeBaseRepository,
    LocalModelRepository,
    MailSettingsRepository,
    MessageRepository,
    ModelConfigRepository,
    NewEmbedding,
    PasswordResetRecord,
    PasswordResetTokenRepository,
    PermissionInfo,
    ProfileVectors,
    ProviderRepository,
    RoleInfo,
    RoleRepository,
    SecretRecord,
    SecretRepository,
    SessionRepository,
    SessionWithUser,
    SetChange,
    SourceCredentialRepository,
    StoredChunk,
    SyncJobRepository,
    UniqueViolationError,
    UserQuery,
    UserRepository,
)
from plummy.application.usage.limits import UsageLimitRepository
from plummy.application.usage.ports import UsageRepository
from plummy.core.ids import new_id
from plummy.core.logging import request_id_var
from plummy.domain.ai import (
    AIProvider,
    DistanceMetric,
    EmbeddingProfile,
    EmbeddingProfileStatus,
    ModelConfig,
    ProviderType,
    TestStatus,
)
from plummy.domain.assistants import Assistant, AssistantRetrieval, AssistantStatus
from plummy.domain.audit import AuditEntry, AuditEvent, AuditOutcome, AuditRecord
from plummy.domain.documents import (
    DeletionReason,
    Document,
    DocumentStatus,
    DocumentVersion,
    IngestionJob,
    JobKind,
    JobResult,
    JobStage,
    JobStatus,
    VersionStatus,
)
from plummy.domain.embedding_migrations import EmbeddingMigrationStatus
from plummy.domain.identity import (
    AuthMethod,
    Group,
    InstanceState,
    SessionRevokeReason,
    SetupCodeDelivery,
    SystemRole,
    User,
    UserIdentity,
    UserSession,
    UserStatus,
)
from plummy.domain.knowledge import (
    DataSource,
    DataSourceStatus,
    DataSourceType,
    KbAccessLevel,
    KbGrant,
    KnowledgeBase,
    PrincipalType,
    SyncOutcome,
)
from plummy.domain.mail import MailSecurity, MailSettings
from plummy.domain.secrets import SecretKind
from plummy.infrastructure.db.chat import (
    SqlConversationRepository,
    SqlGenerationRunRepository,
    SqlMessageRepository,
)
from plummy.infrastructure.db.embedding_migrations import SqlEmbeddingMigrationRepository
from plummy.infrastructure.db.local_models import SqlLocalModelRepository
from plummy.infrastructure.db.models import (
    ActivationTokenModel,
    AIProviderModel,
    ApplicationSettingsModel,
    AssistantChatModelModel,
    AssistantKnowledgeBaseModel,
    AssistantModel,
    AuditLogModel,
    DataSourceModel,
    DocumentChunkModel,
    DocumentModel,
    DocumentVersionModel,
    EmbeddingMigrationModel,
    EmbeddingModel,
    EmbeddingProfileModel,
    GroupModel,
    GroupRoleModel,
    IngestionJobModel,
    InstanceStateModel,
    KnowledgeBaseAccessModel,
    KnowledgeBaseModel,
    KnowledgeBaseSourceModel,
    MailSettingsModel,
    ModelConfigModel,
    PasswordResetTokenModel,
    PermissionModel,
    RoleModel,
    RolePermissionModel,
    SecretReferenceModel,
    SessionModel,
    SyncJobModel,
    UserGroupModel,
    UserIdentityModel,
    UserModel,
    UserRoleModel,
)
from plummy.infrastructure.db.paging import paginate
from plummy.infrastructure.db.retrieval import SqlChunkSearch
from plummy.infrastructure.db.sources import (
    SqlConnectorSettingsRepository,
    SqlSourceCredentialRepository,
    SqlSyncJobRepository,
)
from plummy.infrastructure.db.types import Vector, vector_literal
from plummy.infrastructure.db.usage_limits import SqlNotificationRepository, SqlUsageLimitRepository
from plummy.infrastructure.db.usage_repository import SqlUsageRepository

INSTANCE_STATE_ID = 1


def _user(row: UserModel) -> User:
    return User(
        id=row.id,
        email=row.email,
        display_name=row.display_name,
        password_hash=row.password_hash,
        status=UserStatus(row.status),
        created_at=row.created_at,
        password_changed_at=row.password_changed_at,
        last_login_at=row.last_login_at,
        deleted_at=row.deleted_at,
        locale=row.locale,
    )


def _group(row: GroupModel) -> Group:
    return Group(
        id=row.id,
        name=row.name,
        description=row.description,
        created_at=row.created_at,
        deleted_at=row.deleted_at,
    )


def _search(pattern_source: str, *columns: Any) -> Any:
    pattern = f"%{escape_like(pattern_source)}%"
    return or_(*(column.ilike(pattern, escape="\\") for column in columns))


async def _flush_unique(db: AsyncSession, constraint: str) -> None:
    """Flush; a violation of ``constraint`` becomes :class:`UniqueViolationError` (other errors propagate)."""
    try:
        await db.flush()
    except IntegrityError as exc:
        if constraint in str(exc.orig):
            raise UniqueViolationError(constraint) from None
        raise


def _session(row: SessionModel) -> UserSession:
    return UserSession(
        id=row.id,
        user_id=row.user_id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        revoke_reason=SessionRevokeReason(row.revoke_reason) if row.revoke_reason else None,
        user_agent=row.user_agent,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        auth_method=AuthMethod(row.auth_method),
    )


def _identity(row: UserIdentityModel) -> UserIdentity:
    return UserIdentity(
        id=row.id,
        user_id=row.user_id,
        issuer=row.issuer,
        subject=row.subject,
        email=row.email,
        created_at=row.created_at,
        last_login_at=row.last_login_at,
    )


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def get(self, user_id: UUID) -> User | None:
        row = await self._db.get(UserModel, user_id)
        return _user(row) if row is not None else None

    async def get_for_update(self, user_id: UUID) -> User | None:
        row = await self._db.scalar(
            select(UserModel)
            .where(UserModel.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _user(row) if row is not None else None

    async def get_by_email(self, email: str) -> User | None:
        row = await self._db.scalar(
            select(UserModel).where(UserModel.email == email, UserModel.deleted_at.is_(None))
        )
        return _user(row) if row is not None else None

    async def page(self, query: UserQuery, page: PageRequest) -> Page[User]:
        statement = select(UserModel).where(UserModel.deleted_at.is_(None))
        if query.status is not None:
            statement = statement.where(UserModel.status == query.status.value)
        if query.group_id is not None:
            members = select(UserGroupModel.user_id).where(UserGroupModel.group_id == query.group_id)
            statement = statement.where(UserModel.id.in_(members))
        if query.search:
            statement = statement.where(_search(query.search, UserModel.email, UserModel.display_name))
        return await paginate(self._db, statement, UserModel, page, _user)

    async def existing_ids(self, user_ids: frozenset[UUID]) -> frozenset[UUID]:
        if not user_ids:
            return frozenset()
        rows = await self._db.scalars(
            select(UserModel.id).where(UserModel.id.in_(user_ids), UserModel.deleted_at.is_(None))
        )
        return frozenset(rows.all())

    async def update(self, user: User, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(UserModel)
                .where(UserModel.id == user.id)
                .values(
                    email=user.email,
                    display_name=user.display_name,
                    status=user.status.value,
                    locale=user.locale,
                    deleted_at=user.deleted_at,
                    updated_at=at,
                )
            )
        except IntegrityError as exc:
            if "uq_users_email_active" in str(exc.orig):
                raise UniqueViolationError("uq_users_email_active") from None
            raise

    async def add(self, user: User) -> None:
        self._db.add(
            UserModel(
                id=user.id,
                email=user.email,
                display_name=user.display_name,
                password_hash=user.password_hash,
                status=user.status.value,
                created_at=user.created_at,
                updated_at=user.created_at,
                password_changed_at=user.password_changed_at,
                last_login_at=user.last_login_at,
                deleted_at=user.deleted_at,
                locale=user.locale,
            )
        )
        await _flush_unique(self._db, "uq_users_email_active")

    async def record_login(self, user_id: UUID, *, at: datetime, new_password_hash: str | None) -> None:
        values: dict[str, object] = {"last_login_at": at, "updated_at": at}
        if new_password_hash is not None:
            # Re-hash with current parameters; not a password change, so sessions stay valid.
            values["password_hash"] = new_password_hash
        await self._db.execute(update(UserModel).where(UserModel.id == user_id).values(**values))

    async def set_password(self, user_id: UUID, *, password_hash: str, changed_at: datetime) -> None:
        await self._db.execute(
            update(UserModel)
            .where(UserModel.id == user_id)
            .values(password_hash=password_hash, password_changed_at=changed_at, updated_at=changed_at)
        )


class SqlRoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def assign(self, user_id: UUID, role_key: str, *, granted_by: UUID | None) -> None:
        role_id = await self._db.scalar(select(RoleModel.id).where(RoleModel.key == role_key))
        if role_id is None:
            raise LookupError(f"role {role_key!r} does not exist")
        self._db.add(UserRoleModel(user_id=user_id, role_id=role_id, granted_by=granted_by))
        await self._db.flush()

    async def roles_and_permissions(self, user_id: UUID) -> tuple[frozenset[str], frozenset[str]]:
        direct = select(UserRoleModel.role_id.label("role_id")).where(UserRoleModel.user_id == user_id)
        via_groups = (
            select(GroupRoleModel.role_id.label("role_id"))
            .join(UserGroupModel, UserGroupModel.group_id == GroupRoleModel.group_id)
            .join(GroupModel, GroupModel.id == GroupRoleModel.group_id)
            .where(UserGroupModel.user_id == user_id, GroupModel.deleted_at.is_(None))
        )
        role_ids = union(direct, via_groups).subquery()
        rows = await self._db.execute(
            select(RoleModel.key, PermissionModel.key)
            .select_from(RoleModel)
            .join(role_ids, role_ids.c.role_id == RoleModel.id)
            .outerjoin(RolePermissionModel, RolePermissionModel.role_id == RoleModel.id)
            .outerjoin(PermissionModel, PermissionModel.id == RolePermissionModel.permission_id)
        )
        roles: set[str] = set()
        permissions: set[str] = set()
        for role_key, permission_key in rows:
            roles.add(role_key)
            if permission_key is not None:
                permissions.add(permission_key)
        return frozenset(roles), frozenset(permissions)

    async def catalog(self) -> list[RoleInfo]:
        roles = (await self._db.scalars(select(RoleModel).order_by(RoleModel.key))).all()
        links = await self._db.execute(
            select(RolePermissionModel.role_id, PermissionModel.key)
            .join(PermissionModel, PermissionModel.id == RolePermissionModel.permission_id)
            .order_by(PermissionModel.key)
        )
        by_role: dict[UUID, list[str]] = {}
        for role_id, key in links:
            by_role.setdefault(role_id, []).append(key)
        return [
            RoleInfo(
                key=role.key,
                name=role.name,
                description=role.description,
                is_system=role.is_system,
                permissions=tuple(by_role.get(role.id, [])),
            )
            for role in roles
        ]

    async def permission_catalog(self) -> list[PermissionInfo]:
        rows = await self._db.scalars(select(PermissionModel).order_by(PermissionModel.key))
        return [PermissionInfo(key=row.key, description=row.description) for row in rows]

    async def existing_keys(self) -> frozenset[str]:
        return frozenset((await self._db.scalars(select(RoleModel.key))).all())

    async def user_role_keys(self, user_id: UUID) -> frozenset[str]:
        return (await self.role_keys_for_users([user_id])).get(user_id, frozenset())

    async def role_keys_for_users(self, user_ids: list[UUID]) -> dict[UUID, frozenset[str]]:
        if not user_ids:
            return {}
        rows = await self._db.execute(
            select(UserRoleModel.user_id, RoleModel.key)
            .join(RoleModel, RoleModel.id == UserRoleModel.role_id)
            .where(UserRoleModel.user_id.in_(user_ids))
        )
        result: dict[UUID, set[str]] = {}
        for user_id, key in rows:
            result.setdefault(user_id, set()).add(key)
        return {user_id: frozenset(keys) for user_id, keys in result.items()}

    async def _role_ids(self, keys: frozenset[str]) -> dict[str, UUID]:
        if not keys:
            return {}
        rows = await self._db.execute(select(RoleModel.key, RoleModel.id).where(RoleModel.key.in_(keys)))
        found: dict[str, UUID] = {row.key: row.id for row in rows}
        missing = keys - found.keys()
        if missing:
            raise LookupError(f"roles do not exist: {sorted(missing)}")
        return found

    async def set_user_roles(
        self, user_id: UUID, role_keys: frozenset[str], *, granted_by: UUID | None
    ) -> SetChange[str]:
        current = await self.user_role_keys(user_id)
        added, removed = role_keys - current, current - role_keys
        if removed:
            ids = (await self._role_ids(removed)).values()
            await self._db.execute(
                delete(UserRoleModel).where(UserRoleModel.user_id == user_id, UserRoleModel.role_id.in_(ids))
            )
        for role_id in (await self._role_ids(added)).values():
            self._db.add(UserRoleModel(user_id=user_id, role_id=role_id, granted_by=granted_by))
        await self._db.flush()
        return SetChange(added=added, removed=removed)

    async def group_role_keys(self, group_id: UUID) -> frozenset[str]:
        rows = await self._db.scalars(
            select(RoleModel.key)
            .join(GroupRoleModel, GroupRoleModel.role_id == RoleModel.id)
            .where(GroupRoleModel.group_id == group_id)
        )
        return frozenset(rows.all())

    async def set_group_roles(
        self, group_id: UUID, role_keys: frozenset[str], *, granted_by: UUID | None
    ) -> SetChange[str]:
        current = await self.group_role_keys(group_id)
        added, removed = role_keys - current, current - role_keys
        if removed:
            ids = (await self._role_ids(removed)).values()
            await self._db.execute(
                delete(GroupRoleModel).where(
                    GroupRoleModel.group_id == group_id, GroupRoleModel.role_id.in_(ids)
                )
            )
        for role_id in (await self._role_ids(added)).values():
            self._db.add(GroupRoleModel(group_id=group_id, role_id=role_id, granted_by=granted_by))
        await self._db.flush()
        return SetChange(added=added, removed=removed)

    async def lock_administrators(self) -> None:
        await self._db.execute(
            select(RoleModel.id).where(RoleModel.key == SystemRole.ADMIN.value).with_for_update()
        )

    async def count_active_administrators(self, *, excluding: UUID | None = None) -> int:
        statement = (
            select(func.count(func.distinct(UserModel.id)))
            .select_from(UserRoleModel)
            .join(RoleModel, RoleModel.id == UserRoleModel.role_id)
            .join(UserModel, UserModel.id == UserRoleModel.user_id)
            .where(
                RoleModel.key == SystemRole.ADMIN.value,
                UserModel.status == UserStatus.ACTIVE.value,
                UserModel.deleted_at.is_(None),
            )
        )
        if excluding is not None:
            statement = statement.where(UserModel.id != excluding)
        return int(await self._db.scalar(statement) or 0)


class SqlGroupRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, group: Group) -> None:
        self._db.add(
            GroupModel(
                id=group.id,
                name=group.name,
                description=group.description,
                created_at=group.created_at,
                updated_at=group.created_at,
            )
        )
        await _flush_unique(self._db, "uq_groups_name_active")

    async def get(self, group_id: UUID) -> Group | None:
        row = await self._db.scalar(
            select(GroupModel).where(GroupModel.id == group_id, GroupModel.deleted_at.is_(None))
        )
        return _group(row) if row is not None else None

    async def get_by_name(self, name: str) -> Group | None:
        row = await self._db.scalar(
            select(GroupModel).where(GroupModel.name == name, GroupModel.deleted_at.is_(None))
        )
        return _group(row) if row is not None else None

    async def page(self, search: str | None, page: PageRequest) -> Page[Group]:
        statement = select(GroupModel).where(GroupModel.deleted_at.is_(None))
        if search:
            statement = statement.where(_search(search, GroupModel.name))
        return await paginate(self._db, statement, GroupModel, page, _group)

    async def update(self, group: Group, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(GroupModel)
                .where(GroupModel.id == group.id)
                .values(
                    name=group.name, description=group.description, deleted_at=group.deleted_at, updated_at=at
                )
            )
        except IntegrityError as exc:
            if "uq_groups_name_active" in str(exc.orig):
                raise UniqueViolationError("uq_groups_name_active") from None
            raise

    async def members(self, group_id: UUID) -> list[User]:
        rows = await self._db.scalars(
            select(UserModel)
            .join(UserGroupModel, UserGroupModel.user_id == UserModel.id)
            .where(UserGroupModel.group_id == group_id, UserModel.deleted_at.is_(None))
            .order_by(UserModel.email)
        )
        return [_user(row) for row in rows]

    async def member_counts(self, group_ids: list[UUID]) -> dict[UUID, int]:
        if not group_ids:
            return {}
        rows = await self._db.execute(
            select(UserGroupModel.group_id, func.count())
            .join(UserModel, UserModel.id == UserGroupModel.user_id)
            .where(UserGroupModel.group_id.in_(group_ids), UserModel.deleted_at.is_(None))
            .group_by(UserGroupModel.group_id)
        )
        return {group_id: int(count) for group_id, count in rows}

    async def set_members(self, group_id: UUID, user_ids: frozenset[UUID]) -> SetChange[UUID]:
        current = frozenset(
            (
                await self._db.scalars(
                    select(UserGroupModel.user_id).where(UserGroupModel.group_id == group_id)
                )
            ).all()
        )
        added, removed = user_ids - current, current - user_ids
        if removed:
            await self._db.execute(
                delete(UserGroupModel).where(
                    UserGroupModel.group_id == group_id, UserGroupModel.user_id.in_(removed)
                )
            )
        for user_id in added:
            self._db.add(UserGroupModel(user_id=user_id, group_id=group_id))
        await self._db.flush()
        return SetChange(added=added, removed=removed)

    async def groups_of_user(self, user_id: UUID) -> list[Group]:
        rows = await self._db.scalars(
            select(GroupModel)
            .join(UserGroupModel, UserGroupModel.group_id == GroupModel.id)
            .where(UserGroupModel.user_id == user_id, GroupModel.deleted_at.is_(None))
            .order_by(GroupModel.name)
        )
        return [_group(row) for row in rows]

    async def remove_user_from_all(self, user_id: UUID) -> None:
        await self._db.execute(delete(UserGroupModel).where(UserGroupModel.user_id == user_id))

    async def clear(self, group_id: UUID) -> None:
        await self._db.execute(delete(UserGroupModel).where(UserGroupModel.group_id == group_id))
        await self._db.execute(delete(GroupRoleModel).where(GroupRoleModel.group_id == group_id))


class SqlActivationTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def put(
        self, user_id: UUID, token_hash: bytes, *, expires_at: datetime, created_by: UUID | None
    ) -> None:
        statement = pg_insert(ActivationTokenModel).values(
            user_id=user_id, token_hash=token_hash, expires_at=expires_at, created_by=created_by
        )
        await self._db.execute(
            statement.on_conflict_do_update(
                index_elements=[ActivationTokenModel.user_id],
                set_={
                    "token_hash": statement.excluded.token_hash,
                    "expires_at": statement.excluded.expires_at,
                    "created_by": statement.excluded.created_by,
                    "created_at": func.now(),
                },
            )
        )

    async def find(self, token_hash: bytes) -> ActivationRecord | None:
        row = (
            await self._db.execute(
                select(ActivationTokenModel.user_id, ActivationTokenModel.expires_at).where(
                    ActivationTokenModel.token_hash == token_hash
                )
            )
        ).one_or_none()
        return ActivationRecord(user_id=row[0], expires_at=row[1]) if row is not None else None

    async def delete(self, user_id: UUID) -> None:
        await self._db.execute(delete(ActivationTokenModel).where(ActivationTokenModel.user_id == user_id))


class SqlPasswordResetTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def put(
        self, user_id: UUID, token_hash: bytes, *, created_at: datetime, expires_at: datetime
    ) -> None:
        statement = pg_insert(PasswordResetTokenModel).values(
            user_id=user_id, token_hash=token_hash, created_at=created_at, expires_at=expires_at
        )
        await self._db.execute(
            statement.on_conflict_do_update(
                index_elements=[PasswordResetTokenModel.user_id],
                set_={
                    "token_hash": statement.excluded.token_hash,
                    "created_at": statement.excluded.created_at,
                    "expires_at": statement.excluded.expires_at,
                },
            )
        )

    async def _one(self, condition: ColumnElement[bool]) -> PasswordResetRecord | None:
        row = (
            await self._db.execute(
                select(
                    PasswordResetTokenModel.user_id,
                    PasswordResetTokenModel.created_at,
                    PasswordResetTokenModel.expires_at,
                ).where(condition)
            )
        ).one_or_none()
        return PasswordResetRecord(user_id=row[0], created_at=row[1], expires_at=row[2]) if row else None

    async def find(self, token_hash: bytes) -> PasswordResetRecord | None:
        return await self._one(PasswordResetTokenModel.token_hash == token_hash)

    async def get_for_user(self, user_id: UUID) -> PasswordResetRecord | None:
        return await self._one(PasswordResetTokenModel.user_id == user_id)

    async def delete(self, user_id: UUID) -> None:
        await self._db.execute(
            delete(PasswordResetTokenModel).where(PasswordResetTokenModel.user_id == user_id)
        )

    async def delete_expired(self, *, now: datetime) -> int:
        result = await self._db.execute(
            delete(PasswordResetTokenModel).where(PasswordResetTokenModel.expires_at <= now)
        )
        return int(getattr(result, "rowcount", 0) or 0)


class SqlSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, session: UserSession, token_hash: bytes) -> None:
        self._db.add(
            SessionModel(
                id=session.id,
                user_id=session.user_id,
                token_hash=token_hash,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                user_agent=session.user_agent,
                ip_address=session.ip_address,
                auth_method=session.auth_method.value,
            )
        )
        await self._db.flush()

    async def get_by_token_hash(self, token_hash: bytes) -> SessionWithUser | None:
        row = (
            await self._db.execute(
                select(SessionModel, UserModel)
                .join(UserModel, UserModel.id == SessionModel.user_id)
                .where(SessionModel.token_hash == token_hash)
            )
        ).one_or_none()
        if row is None:
            return None
        return SessionWithUser(session=_session(row[0]), user=_user(row[1]))

    async def get(self, session_id: UUID) -> UserSession | None:
        row = await self._db.get(SessionModel, session_id)
        return _session(row) if row is not None else None

    async def list_for_user(self, user_id: UUID) -> list[UserSession]:
        rows = await self._db.scalars(
            select(SessionModel)
            .where(SessionModel.user_id == user_id, SessionModel.revoked_at.is_(None))
            .order_by(SessionModel.last_seen_at.desc(), SessionModel.id)
        )
        return [_session(row) for row in rows]

    async def touch(self, session_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            update(SessionModel)
            .where(SessionModel.id == session_id, SessionModel.revoked_at.is_(None))
            .values(last_seen_at=at)
        )

    async def revoke(self, session_id: UUID, *, reason: SessionRevokeReason, at: datetime) -> bool:
        result = await self._db.execute(
            update(SessionModel)
            .where(SessionModel.id == session_id, SessionModel.revoked_at.is_(None))
            .values(revoked_at=at, revoke_reason=reason.value)
            .returning(SessionModel.id)
        )
        return result.scalar_one_or_none() is not None

    async def revoke_by_token_hash(
        self, token_hash: bytes, *, reason: SessionRevokeReason, at: datetime
    ) -> UUID | None:
        result = await self._db.execute(
            update(SessionModel)
            .where(SessionModel.token_hash == token_hash, SessionModel.revoked_at.is_(None))
            .values(revoked_at=at, revoke_reason=reason.value)
            .returning(SessionModel.id)
        )
        return result.scalar_one_or_none()

    async def revoke_all_for_user(
        self,
        user_id: UUID,
        *,
        reason: SessionRevokeReason,
        at: datetime,
        auth_method: AuthMethod | None = None,
    ) -> int:
        conditions = [SessionModel.user_id == user_id, SessionModel.revoked_at.is_(None)]
        if auth_method is not None:
            conditions.append(SessionModel.auth_method == auth_method.value)
        result = await self._db.execute(
            update(SessionModel)
            .where(*conditions)
            .values(revoked_at=at, revoke_reason=reason.value)
            .returning(SessionModel.id)
        )
        return len(result.scalars().all())


class SqlIdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def get_by_subject(self, issuer: str, subject: str) -> UserIdentity | None:
        row = await self._db.scalar(
            select(UserIdentityModel).where(
                UserIdentityModel.issuer == issuer, UserIdentityModel.subject == subject
            )
        )
        return _identity(row) if row is not None else None

    async def get_for_user(self, user_id: UUID, issuer: str) -> UserIdentity | None:
        row = await self._db.scalar(
            select(UserIdentityModel).where(
                UserIdentityModel.user_id == user_id, UserIdentityModel.issuer == issuer
            )
        )
        return _identity(row) if row is not None else None

    async def add(self, identity: UserIdentity) -> None:
        self._db.add(
            UserIdentityModel(
                id=identity.id,
                user_id=identity.user_id,
                issuer=identity.issuer,
                subject=identity.subject,
                email=identity.email,
                created_at=identity.created_at,
                last_login_at=identity.last_login_at,
            )
        )
        try:
            await self._db.flush()
        except IntegrityError as exc:
            if "uq_user_identities_" in str(exc.orig):
                raise UniqueViolationError("uq_user_identities") from None
            raise

    async def record_login(self, identity_id: UUID, *, at: datetime, email: str | None) -> None:
        await self._db.execute(
            update(UserIdentityModel)
            .where(UserIdentityModel.id == identity_id)
            .values(last_login_at=at, email=email)
        )

    async def list_for_user(self, user_id: UUID) -> list[UserIdentity]:
        rows = await self._db.scalars(
            select(UserIdentityModel)
            .where(UserIdentityModel.user_id == user_id)
            .order_by(UserIdentityModel.created_at, UserIdentityModel.id)
        )
        return [_identity(row) for row in rows]

    async def delete(self, identity_id: UUID) -> bool:
        result = await self._db.execute(
            delete(UserIdentityModel)
            .where(UserIdentityModel.id == identity_id)
            .returning(UserIdentityModel.id)
        )
        return result.scalar_one_or_none() is not None


class SqlInstanceStateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def _load(self, *, for_update: bool) -> InstanceStateModel:
        statement = select(InstanceStateModel).where(InstanceStateModel.id == INSTANCE_STATE_ID)
        if for_update:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement.execution_options(populate_existing=True))
        if row is None:
            # Created by migration 0002; its absence means the schema is broken, not "uninitialized".
            raise RuntimeError("instance_state row is missing")
        return row

    async def get(self) -> InstanceState:
        return self._domain(await self._load(for_update=False))

    async def get_for_update(self) -> InstanceState:
        return self._domain(await self._load(for_update=True))

    async def save(self, state: InstanceState) -> None:
        await self._db.execute(
            update(InstanceStateModel)
            .where(InstanceStateModel.id == INSTANCE_STATE_ID)
            .values(
                initialized_at=state.initialized_at,
                initialized_by_user_id=state.initialized_by_user_id,
                bootstrap_token_hash=state.bootstrap_token_hash,
                bootstrap_token_expires_at=state.bootstrap_token_expires_at,
                bootstrap_token_used_at=state.bootstrap_token_used_at,
                setup_admin_email=state.setup_admin_email,
                setup_admin_display_name=state.setup_admin_display_name,
                setup_admin_password_hash=state.setup_admin_password_hash,
                setup_admin_locale=state.setup_admin_locale,
                setup_code_hash=state.setup_code_hash,
                setup_code_expires_at=state.setup_code_expires_at,
                setup_code_attempts=state.setup_code_attempts,
                setup_code_requested_at=state.setup_code_requested_at,
                setup_code_delivery=state.setup_code_delivery.value if state.setup_code_delivery else None,
                setup_mail_verified_at=state.setup_mail_verified_at,
                updated_at=func.now(),
            )
        )

    async def default_embedding_profile(self) -> UUID | None:
        return await self._db.scalar(
            select(InstanceStateModel.default_embedding_config_id).where(
                InstanceStateModel.id == INSTANCE_STATE_ID
            )
        )

    async def set_default_embedding_profile(self, profile_id: UUID | None) -> None:
        await self._db.execute(
            update(InstanceStateModel)
            .where(InstanceStateModel.id == INSTANCE_STATE_ID)
            .values(default_embedding_config_id=profile_id, updated_at=func.now())
        )

    async def record_installed_version(self, version: str, *, at: datetime) -> str | None:
        row = await self._load(for_update=True)
        previous = row.installed_version
        if previous != version:
            await self._db.execute(
                update(InstanceStateModel)
                .where(InstanceStateModel.id == INSTANCE_STATE_ID)
                .values(installed_version=version, installed_at=at, updated_at=func.now())
            )
        return previous

    @staticmethod
    def _domain(row: InstanceStateModel) -> InstanceState:
        return InstanceState(
            initialized_at=row.initialized_at,
            initialized_by_user_id=row.initialized_by_user_id,
            bootstrap_token_hash=row.bootstrap_token_hash,
            bootstrap_token_expires_at=row.bootstrap_token_expires_at,
            bootstrap_token_used_at=row.bootstrap_token_used_at,
            setup_admin_email=row.setup_admin_email,
            setup_admin_display_name=row.setup_admin_display_name,
            setup_admin_password_hash=row.setup_admin_password_hash,
            setup_admin_locale=row.setup_admin_locale,
            setup_code_hash=row.setup_code_hash,
            setup_code_expires_at=row.setup_code_expires_at,
            setup_code_attempts=row.setup_code_attempts,
            setup_code_requested_at=row.setup_code_requested_at,
            setup_code_delivery=SetupCodeDelivery(row.setup_code_delivery)
            if row.setup_code_delivery
            else None,
            setup_mail_verified_at=row.setup_mail_verified_at,
        )


def _audit_event(row: AuditLogModel) -> AuditEvent:
    return AuditEvent(
        id=row.id,
        created_at=row.created_at,
        actor_type=row.actor_type,
        actor_user_id=row.actor_user_id,
        action=row.action,
        target_type=row.target_type,
        target_id=row.target_id,
        outcome=row.outcome,
        correlation_id=row.correlation_id,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        user_agent=row.user_agent,
        details=dict(row.details),
    )


MAIL_SETTINGS_ID = 1
APPLICATION_SETTINGS_ID = 1


class SqlMailSettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def _load(self, *, for_update: bool) -> MailSettings | None:
        statement = select(MailSettingsModel).where(MailSettingsModel.id == MAIL_SETTINGS_ID)
        if for_update:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement.execution_options(populate_existing=True))
        if row is None:
            return None
        return MailSettings(
            host=row.host,
            port=row.port,
            security=MailSecurity(row.security),
            sender=row.sender,
            username=row.username,
            password_secret_id=row.password_secret_id,
            provider=row.provider,
            verified_at=row.verified_at,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def get(self) -> MailSettings | None:
        return await self._load(for_update=False)

    async def get_for_update(self) -> MailSettings | None:
        return await self._load(for_update=True)

    async def save(self, settings: MailSettings) -> None:
        values = {
            "host": settings.host,
            "port": settings.port,
            "security": settings.security.value,
            "sender": settings.sender,
            "username": settings.username,
            "password_secret_id": settings.password_secret_id,
            "provider": settings.provider,
            "verified_at": settings.verified_at,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        statement = pg_insert(MailSettingsModel).values(id=MAIL_SETTINGS_ID, **values)
        await self._db.execute(statement.on_conflict_do_update(index_elements=["id"], set_=values))

    async def mark_verified(self, *, at: datetime, updated_at: datetime) -> bool:
        result = await self._db.execute(
            update(MailSettingsModel)
            .where(MailSettingsModel.id == MAIL_SETTINGS_ID, MailSettingsModel.updated_at == updated_at)
            .values(verified_at=at)
        )
        return bool(getattr(result, "rowcount", 0))


class SqlApplicationSettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def organization_name(self) -> str | None:
        data = await self._db.scalar(
            select(ApplicationSettingsModel.data).where(
                ApplicationSettingsModel.id == APPLICATION_SETTINGS_ID
            )
        )
        name = (data or {}).get("organization_name")
        return name if isinstance(name, str) else None

    async def set_organization_name(self, name: str, *, at: datetime, by: UUID | None) -> None:
        # ``jsonb || jsonb`` keeps the other keys of the document.
        patch = func.jsonb_build_object("organization_name", name)
        await self._db.execute(
            update(ApplicationSettingsModel)
            .where(ApplicationSettingsModel.id == APPLICATION_SETTINGS_ID)
            .values(data=ApplicationSettingsModel.data.op("||")(patch), updated_at=at, updated_by=by)
        )


class SqlAuditLog:
    """Append-only: the services only INSERT (DATABASE_SCHEMA.md §7.3); their database role cannot UPDATE or
    DELETE (ADR-024). ``delete_older_than`` is retention, run under the schema owner role."""

    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def record(self, entry: AuditEntry) -> None:
        self._db.add(
            AuditLogModel(
                id=new_id(),
                actor_type=entry.actor_type.value,
                actor_user_id=entry.actor_user_id,
                action=entry.action.value,
                target_type=entry.target_type,
                target_id=entry.target_id,
                outcome=entry.outcome.value,
                correlation_id=request_id_var.get(),
                ip_address=entry.ip_address,
                user_agent=entry.user_agent[:512] if entry.user_agent else None,
                details=dict(entry.details),
            )
        )
        await self._db.flush()

    async def page(self, query: AuditQuery, page: PageRequest) -> Page[AuditEvent]:
        statement = select(AuditLogModel)
        for column, value in (
            (AuditLogModel.action, query.action),
            (AuditLogModel.actor_user_id, query.actor_user_id),
            (AuditLogModel.target_type, query.target_type),
            (AuditLogModel.target_id, query.target_id),
            (AuditLogModel.outcome, query.outcome),
        ):
            if value is not None:
                statement = statement.where(column == value)
        if query.created_from is not None:
            statement = statement.where(AuditLogModel.created_at >= query.created_from)
        if query.created_to is not None:
            statement = statement.where(AuditLogModel.created_at < query.created_to)
        if query.actor is not None:
            actors = select(UserModel.id).where(
                _search(query.actor.strip(), UserModel.email, UserModel.display_name)
            )
            statement = statement.where(AuditLogModel.actor_user_id.in_(actors))
        return await paginate(self._db, statement, AuditLogModel, page, _audit_event)

    async def labels(self, events: Sequence[AuditEvent], target_types: Collection[str]) -> AuditLabels:
        wanted: dict[str, set[UUID]] = {}
        for event in events:
            kind, target_id = event.target_type, event.target_id
            if kind is not None and kind in target_types and target_id is not None:
                wanted.setdefault(kind, set()).add(target_id)
        session_owners: dict[UUID, UUID] = {}
        if wanted.get("session"):
            rows = await self._db.execute(
                select(SessionModel.id, SessionModel.user_id).where(SessionModel.id.in_(wanted["session"]))
            )
            session_owners = {row.id: row.user_id for row in rows}
        user_ids = {event.actor_user_id for event in events if event.actor_user_id is not None}
        user_ids |= wanted.get("user", set()) | set(session_owners.values())
        users: dict[UUID, AuditUserLabel] = {}
        if user_ids:
            rows = await self._db.execute(
                select(UserModel.id, UserModel.display_name, UserModel.email).where(
                    UserModel.id.in_(user_ids)
                )
            )
            users = {row.id: AuditUserLabel(display_name=row.display_name, email=row.email) for row in rows}

        def person(user_id: UUID) -> str | None:
            label = users.get(user_id)
            return f"{label.display_name} <{label.email}>" if label is not None else None

        targets: dict[tuple[str, UUID], str] = {}
        for user_id in wanted.get("user", set()):
            if (name := person(user_id)) is not None:
                targets["user", user_id] = name
        for session_id, owner in session_owners.items():
            if (name := person(owner)) is not None:
                targets["session", session_id] = name
        named: dict[str, tuple[Any, Any]] = {
            "group": (GroupModel.id, GroupModel.name),
            "ai_provider": (AIProviderModel.id, AIProviderModel.name),
            "model_config": (
                ModelConfigModel.id,
                func.coalesce(ModelConfigModel.display_name, ModelConfigModel.model_id),
            ),
            "embedding_profile": (EmbeddingProfileModel.id, EmbeddingProfileModel.name),
            "knowledge_base": (KnowledgeBaseModel.id, KnowledgeBaseModel.name),
            "assistant": (AssistantModel.id, AssistantModel.name),
        }
        for kind, (id_column, name_column) in named.items():
            ids = wanted.get(kind)
            if not ids:
                continue
            rows = await self._db.execute(select(id_column, name_column).where(id_column.in_(ids)))
            for row_id, row_name in rows:
                targets[kind, row_id] = str(row_name)
        return AuditLabels(users=users, targets=targets)

    async def get(self, event_id: UUID) -> AuditEvent | None:
        row = await self._db.get(AuditLogModel, event_id)
        return _audit_event(row) if row is not None else None

    async def successful_since(self, since: datetime, actions: Collection[str]) -> list[AuditRecord]:
        rows = await self._db.execute(
            select(
                AuditLogModel.action,
                AuditLogModel.target_type,
                AuditLogModel.target_id,
                AuditLogModel.created_at,
            )
            .where(
                AuditLogModel.action.in_(list(actions)),
                AuditLogModel.outcome == AuditOutcome.SUCCESS.value,
                AuditLogModel.created_at >= since,
            )
            .order_by(AuditLogModel.created_at, AuditLogModel.id)
        )
        return [AuditRecord(row.action, row.target_type, row.target_id, row.created_at) for row in rows]

    async def count_successful_since(self, since: datetime, actions: Collection[str]) -> dict[str, int]:
        rows = await self._db.execute(
            select(AuditLogModel.action, func.count())
            .where(
                AuditLogModel.action.in_(list(actions)),
                AuditLogModel.outcome == AuditOutcome.SUCCESS.value,
                AuditLogModel.created_at >= since,
            )
            .group_by(AuditLogModel.action)
        )
        return {str(action): int(count) for action, count in rows.all()}

    async def count_older_than(self, cutoff: datetime) -> int:
        count = await self._db.scalar(
            select(func.count()).select_from(AuditLogModel).where(AuditLogModel.created_at < cutoff)
        )
        return int(count or 0)

    async def delete_older_than(self, cutoff: datetime, *, limit: int) -> int:
        oldest = (
            select(AuditLogModel.id)
            .where(AuditLogModel.created_at < cutoff)
            .order_by(AuditLogModel.created_at)
            .limit(limit)
        )
        result = await self._db.execute(delete(AuditLogModel).where(AuditLogModel.id.in_(oldest)))
        return int(getattr(result, "rowcount", 0) or 0)


def _secret(row: SecretReferenceModel) -> SecretRecord:
    return SecretRecord(
        id=row.id,
        kind=SecretKind(row.kind),
        encrypted=EncryptedSecret(
            key_id=row.key_id, algorithm=row.algorithm, nonce=row.nonce, ciphertext=row.ciphertext
        ),
        hint=row.hint,
    )


class SqlSecretRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, record: SecretRecord, *, at: datetime) -> None:
        self._session.add(
            SecretReferenceModel(
                id=record.id,
                kind=record.kind.value,
                ciphertext=record.encrypted.ciphertext,
                nonce=record.encrypted.nonce,
                key_id=record.encrypted.key_id,
                algorithm=record.encrypted.algorithm,
                hint=record.hint,
                created_at=at,
                updated_at=at,
            )
        )
        await self._session.flush()

    async def get(self, secret_id: UUID) -> SecretRecord | None:
        row = await self._session.get(SecretReferenceModel, secret_id)
        return _secret(row) if row is not None else None

    async def get_for_update(self, secret_id: UUID) -> SecretRecord | None:
        row = await self._session.scalar(
            select(SecretReferenceModel)
            .where(SecretReferenceModel.id == secret_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _secret(row) if row is not None else None

    async def _write(self, secret_id: UUID, values: dict[str, Any]) -> None:
        await self._session.execute(
            update(SecretReferenceModel).where(SecretReferenceModel.id == secret_id).values(**values)
        )

    async def replace(
        self, secret_id: UUID, encrypted: EncryptedSecret, *, hint: str | None, at: datetime
    ) -> None:
        await self._write(
            secret_id,
            {
                "ciphertext": encrypted.ciphertext,
                "nonce": encrypted.nonce,
                "key_id": encrypted.key_id,
                "algorithm": encrypted.algorithm,
                "hint": hint,
                "updated_at": at,
            },
        )

    async def reencrypt(self, secret_id: UUID, encrypted: EncryptedSecret, *, at: datetime) -> None:
        await self._write(
            secret_id,
            {
                "ciphertext": encrypted.ciphertext,
                "nonce": encrypted.nonce,
                "key_id": encrypted.key_id,
                "algorithm": encrypted.algorithm,
                "rotated_at": at,
            },
        )

    async def delete(self, secret_id: UUID) -> None:
        await self._session.execute(delete(SecretReferenceModel).where(SecretReferenceModel.id == secret_id))

    async def count_by_key_id(self) -> dict[str, int]:
        rows = await self._session.execute(
            select(SecretReferenceModel.key_id, func.count().label("total")).group_by(
                SecretReferenceModel.key_id
            )
        )
        return {row.key_id: row.total for row in rows}

    async def ids_not_on_key(self, key_id: str, *, after: UUID | None, limit: int) -> list[UUID]:
        statement = select(SecretReferenceModel.id).where(SecretReferenceModel.key_id != key_id)
        if after is not None:
            statement = statement.where(SecretReferenceModel.id > after)
        result = await self._session.scalars(statement.order_by(SecretReferenceModel.id).limit(limit))
        return list(result.all())


# --- AI providers ---------------------------------------------------------------------------------------


def _provider(row: AIProviderModel, hint: str | None) -> AIProvider:
    timeout = row.settings.get("timeout_seconds")
    return AIProvider(
        id=row.id,
        name=row.name,
        provider_type=ProviderType(row.provider_type),
        base_url=row.base_url,
        secret_id=row.secret_ref_id,
        secret_hint=hint,
        timeout_seconds=timeout if isinstance(timeout, int) else 60,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_test_at=row.last_test_at,
        last_test_status=TestStatus(row.last_test_status) if row.last_test_status else None,
        last_test_error=row.last_test_error,
        deleted_at=row.deleted_at,
    )


class SqlProviderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    def _select(self) -> Select[AIProviderModel, str | None]:
        return (
            select(AIProviderModel, SecretReferenceModel.hint)
            .outerjoin(SecretReferenceModel, SecretReferenceModel.id == AIProviderModel.secret_ref_id)
            .where(AIProviderModel.deleted_at.is_(None))
        )

    async def _one(self, statement: Select[AIProviderModel, str | None]) -> AIProvider | None:
        row = (await self._db.execute(statement)).first()
        return _provider(row[0], row[1]) if row is not None else None

    async def add(self, provider: AIProvider) -> None:
        self._db.add(
            AIProviderModel(
                id=provider.id,
                name=provider.name,
                provider_type=str(provider.provider_type),
                base_url=provider.base_url,
                secret_ref_id=provider.secret_id,
                settings={"timeout_seconds": provider.timeout_seconds},
                enabled=provider.enabled,
                created_at=provider.created_at,
                updated_at=provider.updated_at,
            )
        )
        await _flush_unique(self._db, "uq_ai_providers_name_active")

    async def get(self, provider_id: UUID) -> AIProvider | None:
        return await self._one(self._select().where(AIProviderModel.id == provider_id))

    async def get_for_update(self, provider_id: UUID) -> AIProvider | None:
        return await self._one(
            self._select().where(AIProviderModel.id == provider_id).with_for_update(of=AIProviderModel)
        )

    async def get_by_name(self, name: str) -> AIProvider | None:
        return await self._one(self._select().where(AIProviderModel.name == name))

    async def first_of_type(self, provider_type: ProviderType) -> AIProvider | None:
        return await self._one(
            self._select()
            .where(AIProviderModel.provider_type == str(provider_type))
            .order_by(AIProviderModel.created_at, AIProviderModel.id)
            .limit(1)
        )

    async def page(self, page: PageRequest) -> Page[AIProvider]:
        statement = select(AIProviderModel).where(AIProviderModel.deleted_at.is_(None))
        result = await paginate(self._db, statement, AIProviderModel, page, lambda row: row)
        secret_ids = [row.secret_ref_id for row in result.items if row.secret_ref_id is not None]
        hints: dict[UUID, str | None] = {}
        if secret_ids:
            rows = await self._db.execute(
                select(SecretReferenceModel.id, SecretReferenceModel.hint).where(
                    SecretReferenceModel.id.in_(secret_ids)
                )
            )
            hints = dict(rows.all())
        items = [
            _provider(row, hints.get(row.secret_ref_id) if row.secret_ref_id else None)
            for row in result.items
        ]
        return Page(items=items, next_cursor=result.next_cursor)

    async def update(self, provider: AIProvider, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(AIProviderModel)
                .where(AIProviderModel.id == provider.id)
                .values(
                    name=provider.name,
                    base_url=provider.base_url,
                    secret_ref_id=provider.secret_id,
                    settings={"timeout_seconds": provider.timeout_seconds},
                    enabled=provider.enabled,
                    last_test_at=provider.last_test_at,
                    last_test_status=str(provider.last_test_status) if provider.last_test_status else None,
                    last_test_error=provider.last_test_error,
                    deleted_at=provider.deleted_at,
                    updated_at=at,
                )
            )
        except IntegrityError as exc:
            if "uq_ai_providers_name_active" in str(exc.orig):
                raise UniqueViolationError("uq_ai_providers_name_active") from None
            raise

    async def record_test(
        self, provider_id: UUID, *, at: datetime, status: TestStatus, error_code: str | None
    ) -> None:
        await self._db.execute(
            update(AIProviderModel)
            .where(AIProviderModel.id == provider_id)
            .values(last_test_at=at, last_test_status=str(status), last_test_error=error_code)
        )


def _model_config(row: ModelConfigModel) -> ModelConfig:
    return ModelConfig(
        id=row.id,
        provider_id=row.provider_id,
        model_id=row.model_id,
        display_name=row.display_name,
        context_window=row.context_window,
        max_output_tokens=row.max_output_tokens,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
        kind=row.kind,
    )


class SqlModelConfigRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def list_for_provider(self, provider_id: UUID) -> list[ModelConfig]:
        rows = await self._db.scalars(
            select(ModelConfigModel)
            .where(ModelConfigModel.provider_id == provider_id)
            .order_by(ModelConfigModel.model_id, ModelConfigModel.id)
        )
        return [_model_config(row) for row in rows]

    async def get(self, provider_id: UUID, config_id: UUID) -> ModelConfig | None:
        row = await self._db.scalar(
            select(ModelConfigModel).where(
                ModelConfigModel.id == config_id, ModelConfigModel.provider_id == provider_id
            )
        )
        return _model_config(row) if row is not None else None

    async def find(self, config_id: UUID) -> ModelConfig | None:
        row = await self._db.get(ModelConfigModel, config_id)
        return _model_config(row) if row is not None else None

    async def add(self, model: ModelConfig) -> None:
        self._db.add(
            ModelConfigModel(
                id=model.id,
                provider_id=model.provider_id,
                model_id=model.model_id,
                display_name=model.display_name,
                kind=model.kind,
                context_window=model.context_window,
                max_output_tokens=model.max_output_tokens,
                enabled=model.enabled,
                created_at=model.created_at,
                updated_at=model.updated_at,
            )
        )
        await _flush_unique(self._db, "uq_model_configs_provider_id_model_id")

    async def update(self, model: ModelConfig, *, at: datetime) -> None:
        await self._db.execute(
            update(ModelConfigModel)
            .where(ModelConfigModel.id == model.id)
            .values(
                display_name=model.display_name,
                context_window=model.context_window,
                max_output_tokens=model.max_output_tokens,
                enabled=model.enabled,
                updated_at=at,
            )
        )

    async def delete(self, config_id: UUID) -> None:
        await self._db.execute(delete(ModelConfigModel).where(ModelConfigModel.id == config_id))

    async def delete_for_provider(self, provider_id: UUID) -> int:
        result = await self._db.execute(
            delete(ModelConfigModel).where(ModelConfigModel.provider_id == provider_id)
        )
        return int(getattr(result, "rowcount", 0) or 0)


def _embedding_profile(row: EmbeddingProfileModel) -> EmbeddingProfile:
    return EmbeddingProfile(
        id=row.id,
        name=row.name,
        provider_id=row.provider_id,
        model_id=row.model_id,
        dimensions=row.dimensions,
        distance_metric=DistanceMetric(row.distance_metric),
        normalize=row.normalize,
        max_input_tokens=row.max_input_tokens,
        status=EmbeddingProfileStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlEmbeddingProfileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def page(self, page: PageRequest) -> Page[EmbeddingProfile]:
        return await paginate(
            self._db, select(EmbeddingProfileModel), EmbeddingProfileModel, page, _embedding_profile
        )

    async def options(self) -> list[EmbeddingOption]:
        used = (
            select(func.count())
            .select_from(KnowledgeBaseModel)
            .where(
                KnowledgeBaseModel.embedding_config_id == EmbeddingProfileModel.id,
                KnowledgeBaseModel.deleted_at.is_(None),
            )
            .correlate(EmbeddingProfileModel)
            .scalar_subquery()
        )
        rows = await self._db.execute(
            select(EmbeddingProfileModel, AIProviderModel, SecretReferenceModel.hint, used)
            .join(AIProviderModel, AIProviderModel.id == EmbeddingProfileModel.provider_id)
            .outerjoin(SecretReferenceModel, SecretReferenceModel.id == AIProviderModel.secret_ref_id)
            .where(
                EmbeddingProfileModel.status == str(EmbeddingProfileStatus.ACTIVE),
                AIProviderModel.deleted_at.is_(None),
            )
            .order_by(EmbeddingProfileModel.name, EmbeddingProfileModel.id)
        )
        return [
            EmbeddingOption(_embedding_profile(profile), _provider(provider, hint), int(count or 0))
            for profile, provider, hint, count in rows
        ]

    async def for_model(self, provider_id: UUID, model_id: str) -> EmbeddingProfile | None:
        row = await self._db.scalar(
            select(EmbeddingProfileModel)
            .where(
                EmbeddingProfileModel.provider_id == provider_id,
                EmbeddingProfileModel.model_id == model_id,
                EmbeddingProfileModel.status != str(EmbeddingProfileStatus.RETIRED),
            )
            .order_by(
                (EmbeddingProfileModel.status == str(EmbeddingProfileStatus.ACTIVE)).desc(),
                EmbeddingProfileModel.created_at.desc(),
            )
            .limit(1)
        )
        return _embedding_profile(row) if row is not None else None

    async def get(self, profile_id: UUID) -> EmbeddingProfile | None:
        row = await self._db.get(EmbeddingProfileModel, profile_id)
        return _embedding_profile(row) if row is not None else None

    async def get_by_name(self, name: str) -> EmbeddingProfile | None:
        row = await self._db.scalar(select(EmbeddingProfileModel).where(EmbeddingProfileModel.name == name))
        return _embedding_profile(row) if row is not None else None

    async def add(self, profile: EmbeddingProfile) -> None:
        self._db.add(
            EmbeddingProfileModel(
                id=profile.id,
                name=profile.name,
                provider_id=profile.provider_id,
                model_id=profile.model_id,
                dimensions=profile.dimensions,
                distance_metric=str(profile.distance_metric),
                normalize=profile.normalize,
                max_input_tokens=profile.max_input_tokens,
                status=str(profile.status),
                created_at=profile.created_at,
                updated_at=profile.updated_at,
            )
        )
        await _flush_unique(self._db, "uq_embedding_provider_configs_name")

    async def update(self, profile: EmbeddingProfile, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(EmbeddingProfileModel)
                .where(EmbeddingProfileModel.id == profile.id)
                .values(name=profile.name, status=str(profile.status), updated_at=at)
            )
        except IntegrityError as exc:
            if "uq_embedding_provider_configs_name" in str(exc.orig):
                raise UniqueViolationError("uq_embedding_provider_configs_name") from None
            raise

    async def count_for_provider(self, provider_id: UUID) -> int:
        count = await self._db.scalar(
            select(func.count())
            .select_from(EmbeddingProfileModel)
            .where(EmbeddingProfileModel.provider_id == provider_id)
        )
        return int(count or 0)

    async def lock(self, profile_id: UUID) -> bool:
        row = await self._db.scalar(
            select(EmbeddingProfileModel.id).where(EmbeddingProfileModel.id == profile_id).with_for_update()
        )
        return row is not None

    async def vectors(self, profile_id: UUID) -> ProfileVectors:
        vectors = await self._db.scalar(
            select(func.count())
            .select_from(EmbeddingModel)
            .where(EmbeddingModel.embedding_config_id == profile_id)
        )
        knowledge_bases, migrations = await self._users(profile_id)
        return ProfileVectors(
            vectors=int(vectors or 0), knowledge_bases=knowledge_bases, migrations=migrations
        )

    async def in_use(self, profile_id: UUID) -> bool:
        return any(await self._users(profile_id))

    async def _users(self, profile_id: UUID) -> tuple[int, int]:
        knowledge_bases = await self._db.scalar(
            select(func.count())
            .select_from(KnowledgeBaseModel)
            .where(
                KnowledgeBaseModel.embedding_config_id == profile_id, KnowledgeBaseModel.deleted_at.is_(None)
            )
        )
        migrations = await self._db.scalar(
            select(func.count())
            .select_from(EmbeddingMigrationModel)
            .where(
                EmbeddingMigrationModel.target_config_id == profile_id,
                EmbeddingMigrationModel.status == str(EmbeddingMigrationStatus.RUNNING),
            )
        )
        return int(knowledge_bases or 0), int(migrations or 0)

    async def delete_vectors(self, profile_id: UUID, *, limit: int) -> int:
        batch = select(EmbeddingModel.id).where(EmbeddingModel.embedding_config_id == profile_id).limit(limit)
        result = await self._db.execute(
            delete(EmbeddingModel).where(EmbeddingModel.id.in_(batch.scalar_subquery()))
        )
        return int(getattr(result, "rowcount", 0) or 0)


def _knowledge_base(row: KnowledgeBaseModel) -> KnowledgeBase:
    return KnowledgeBase(
        id=row.id,
        name=row.name,
        description=row.description,
        embedding_profile_id=row.embedding_config_id,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
    )


def _grant(row: KnowledgeBaseAccessModel) -> KbGrant:
    principal_type = PrincipalType(row.principal_type)
    principal_id = row.user_id if principal_type is PrincipalType.USER else row.group_id
    if principal_id is None:  # excluded by the "principal" CHECK constraint
        raise ValueError("knowledge base grant without a principal")
    return KbGrant(
        principal_type=principal_type,
        principal_id=principal_id,
        access_level=KbAccessLevel(row.access_level),
        granted_by=row.granted_by,
        created_at=row.created_at,
    )


def _groups_of(user_id: UUID) -> Select[UUID]:
    """Non-deleted groups the user belongs to: deleting a group takes its grants away at once."""
    return (
        select(UserGroupModel.group_id)
        .join(GroupModel, GroupModel.id == UserGroupModel.group_id)
        .where(UserGroupModel.user_id == user_id, GroupModel.deleted_at.is_(None))
    )


class SqlKnowledgeBaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, kb: KnowledgeBase) -> None:
        self._db.add(
            KnowledgeBaseModel(
                id=kb.id,
                name=kb.name,
                description=kb.description,
                embedding_config_id=kb.embedding_profile_id,
                created_by=kb.created_by,
                created_at=kb.created_at,
                updated_at=kb.updated_at,
            )
        )
        await _flush_unique(self._db, "uq_knowledge_bases_name_active")

    async def get(self, kb_id: UUID) -> KnowledgeBase | None:
        row = await self._db.scalar(
            select(KnowledgeBaseModel).where(
                KnowledgeBaseModel.id == kb_id, KnowledgeBaseModel.deleted_at.is_(None)
            )
        )
        return _knowledge_base(row) if row is not None else None

    async def get_for_update(self, kb_id: UUID) -> KnowledgeBase | None:
        row = await self._db.scalar(
            select(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.id == kb_id, KnowledgeBaseModel.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _knowledge_base(row) if row is not None else None

    async def get_by_name(self, name: str) -> KnowledgeBase | None:
        row = await self._db.scalar(
            select(KnowledgeBaseModel).where(
                KnowledgeBaseModel.name == name, KnowledgeBaseModel.deleted_at.is_(None)
            )
        )
        return _knowledge_base(row) if row is not None else None

    async def update(self, kb: KnowledgeBase, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(KnowledgeBaseModel)
                .where(KnowledgeBaseModel.id == kb.id)
                .values(name=kb.name, description=kb.description, updated_at=at)
            )
        except IntegrityError as exc:
            if "uq_knowledge_bases_name_active" in str(exc.orig):
                raise UniqueViolationError("uq_knowledge_bases_name_active") from None
            raise

    async def mark_deleted(self, kb_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            delete(AssistantKnowledgeBaseModel).where(AssistantKnowledgeBaseModel.knowledge_base_id == kb_id)
        )
        await self._db.execute(
            delete(KnowledgeBaseAccessModel).where(KnowledgeBaseAccessModel.knowledge_base_id == kb_id)
        )
        await self._db.execute(
            delete(KnowledgeBaseSourceModel).where(KnowledgeBaseSourceModel.knowledge_base_id == kb_id)
        )
        await self._db.execute(
            update(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.id == kb_id, KnowledgeBaseModel.deleted_at.is_(None))
            .values(deleted_at=at, updated_at=at)
        )

    async def grants(self, kb_id: UUID) -> list[KbGrant]:
        rows = await self._db.scalars(
            select(KnowledgeBaseAccessModel)
            .where(KnowledgeBaseAccessModel.knowledge_base_id == kb_id)
            .order_by(
                KnowledgeBaseAccessModel.principal_type.desc(),  # 'user' before 'group'
                func.coalesce(KnowledgeBaseAccessModel.user_id, KnowledgeBaseAccessModel.group_id),
            )
        )
        return [_grant(row) for row in rows]

    async def replace_grants(
        self, kb_id: UUID, grants: Sequence[KbGrant], *, granted_by: UUID, at: datetime
    ) -> None:
        current = {grant.key: grant for grant in await self.grants(kb_id)}
        wanted = {grant.key: grant for grant in grants}
        for key in current.keys() - wanted.keys():
            principal_type, principal_id = key
            column = (
                KnowledgeBaseAccessModel.user_id
                if principal_type is PrincipalType.USER
                else KnowledgeBaseAccessModel.group_id
            )
            await self._db.execute(
                delete(KnowledgeBaseAccessModel).where(
                    KnowledgeBaseAccessModel.knowledge_base_id == kb_id, column == principal_id
                )
            )
        for key, grant in wanted.items():
            existing = current.get(key)
            if existing is not None and existing.access_level is grant.access_level:
                continue
            is_user = grant.principal_type is PrincipalType.USER
            if existing is not None:
                column = KnowledgeBaseAccessModel.user_id if is_user else KnowledgeBaseAccessModel.group_id
                await self._db.execute(
                    update(KnowledgeBaseAccessModel)
                    .where(KnowledgeBaseAccessModel.knowledge_base_id == kb_id, column == grant.principal_id)
                    .values(access_level=str(grant.access_level), granted_by=granted_by, created_at=at)
                )
                continue
            self._db.add(
                KnowledgeBaseAccessModel(
                    id=new_id(),
                    knowledge_base_id=kb_id,
                    principal_type=str(grant.principal_type),
                    user_id=grant.principal_id if is_user else None,
                    group_id=None if is_user else grant.principal_id,
                    access_level=str(grant.access_level),
                    granted_by=granted_by,
                    created_at=at,
                )
            )
        await self._db.flush()

    async def page(self, page: PageRequest, *, visible_to: UUID | None) -> Page[KnowledgeBase]:
        statement = select(KnowledgeBaseModel).where(KnowledgeBaseModel.deleted_at.is_(None))
        if visible_to is not None:
            granted = select(KnowledgeBaseAccessModel.knowledge_base_id).where(
                or_(
                    KnowledgeBaseAccessModel.user_id == visible_to,
                    KnowledgeBaseAccessModel.group_id.in_(_groups_of(visible_to)),
                )
            )
            statement = statement.where(KnowledgeBaseModel.id.in_(granted))
        return await paginate(self._db, statement, KnowledgeBaseModel, page, _knowledge_base)

    async def grants_of_user(self, user_id: UUID, kb_ids: list[UUID]) -> dict[UUID, list[KbAccessLevel]]:
        if not kb_ids:
            return {}
        rows = await self._db.execute(
            select(KnowledgeBaseAccessModel.knowledge_base_id, KnowledgeBaseAccessModel.access_level).where(
                KnowledgeBaseAccessModel.knowledge_base_id.in_(kb_ids),
                or_(
                    KnowledgeBaseAccessModel.user_id == user_id,
                    KnowledgeBaseAccessModel.group_id.in_(_groups_of(user_id)),
                ),
            )
        )
        grants: dict[UUID, list[KbAccessLevel]] = {}
        for kb_id, level in rows.all():
            grants.setdefault(kb_id, []).append(KbAccessLevel(level))
        return grants

    async def indexing_stats(self, kb_ids: list[UUID]) -> dict[UUID, IndexingStats]:
        if not kb_ids:
            return {}
        rows = await self._db.execute(
            select(KnowledgeBaseSourceModel.knowledge_base_id, DocumentModel.processing_status, func.count())
            .join(DataSourceModel, DataSourceModel.id == KnowledgeBaseSourceModel.data_source_id)
            .join(DocumentModel, DocumentModel.data_source_id == KnowledgeBaseSourceModel.data_source_id)
            .where(
                KnowledgeBaseSourceModel.knowledge_base_id.in_(kb_ids),
                DataSourceModel.deleted_at.is_(None),
                DocumentModel.deleted_at.is_(None),
            )
            .group_by(KnowledgeBaseSourceModel.knowledge_base_id, DocumentModel.processing_status)
        )
        counts: dict[UUID, dict[DocumentStatus, int]] = {}
        for kb_id, status, count in rows.all():
            counts.setdefault(kb_id, {})[DocumentStatus(status)] = int(count)
        return {
            kb_id: IndexingStats(
                documents_total=sum(by_status.values()),
                indexed=by_status.get(DocumentStatus.INDEXED, 0),
                processing=by_status.get(DocumentStatus.PENDING, 0)
                + by_status.get(DocumentStatus.PROCESSING, 0),
                failed=by_status.get(DocumentStatus.FAILED, 0),
            )
            for kb_id, by_status in counts.items()
        }

    async def lock_shared(self, kb_ids: Sequence[UUID]) -> None:
        if kb_ids:
            await self._db.execute(
                select(KnowledgeBaseModel.id)
                .where(KnowledgeBaseModel.id.in_(kb_ids))
                .order_by(KnowledgeBaseModel.id)
                .with_for_update(read=True)
            )

    async def linked_to_source(self, source_id: UUID, *, lock: bool = False) -> list[KnowledgeBase]:
        statement = (
            select(KnowledgeBaseModel)
            .join(
                KnowledgeBaseSourceModel, KnowledgeBaseSourceModel.knowledge_base_id == KnowledgeBaseModel.id
            )
            .where(
                KnowledgeBaseSourceModel.data_source_id == source_id, KnowledgeBaseModel.deleted_at.is_(None)
            )
            .order_by(KnowledgeBaseModel.id)
        )
        if lock:
            statement = statement.with_for_update(read=True, of=KnowledgeBaseModel).execution_options(
                populate_existing=True
            )
        rows = await self._db.scalars(statement)
        return [_knowledge_base(row) for row in rows]


def _live_links() -> Select[UUID, UUID]:
    """Links of assistants to knowledge bases that are not deleted."""
    return select(
        AssistantKnowledgeBaseModel.assistant_id, AssistantKnowledgeBaseModel.knowledge_base_id
    ).join(
        KnowledgeBaseModel,
        and_(
            KnowledgeBaseModel.id == AssistantKnowledgeBaseModel.knowledge_base_id,
            KnowledgeBaseModel.deleted_at.is_(None),
        ),
    )


def _assistant(
    row: AssistantModel, knowledge_base_ids: Sequence[UUID], extra_model_ids: Sequence[UUID] = ()
) -> Assistant:
    if row.model_config_id is None:  # only deleted assistants, which are never loaded (CHECK constraint)
        raise ValueError("assistant without a chat model")
    retrieval = row.retrieval_settings
    return Assistant(
        id=row.id,
        name=row.name,
        description=row.description,
        instructions=row.instructions,
        model_config_id=row.model_config_id,
        embedding_profile_id=row.embedding_config_id,
        retrieval=AssistantRetrieval(
            top_k=int(retrieval["top_k"]),
            vector_top_k=int(retrieval["vector_top_k"]),
            keyword_top_k=int(retrieval["keyword_top_k"]),
            rrf_k=int(retrieval["rrf_k"]),
            vector_weight=float(retrieval["vector_weight"]),
            keyword_weight=float(retrieval["keyword_weight"]),
        ),
        max_context_tokens=row.max_context_tokens,
        max_history_messages=row.max_history_messages,
        max_output_tokens=row.max_output_tokens,
        status=AssistantStatus(row.status),
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        knowledge_base_ids=tuple(sorted(knowledge_base_ids)),
        deleted_at=row.deleted_at,
        extra_model_config_ids=tuple(sorted(extra_model_ids)),
    )


def _assistant_values(assistant: Assistant) -> dict[str, Any]:
    retrieval = assistant.retrieval
    return {
        "name": assistant.name,
        "description": assistant.description,
        "instructions": assistant.instructions,
        "model_config_id": assistant.model_config_id,
        "embedding_config_id": assistant.embedding_profile_id,
        "retrieval_settings": {
            "top_k": retrieval.top_k,
            "vector_top_k": retrieval.vector_top_k,
            "keyword_top_k": retrieval.keyword_top_k,
            "rrf_k": retrieval.rrf_k,
            "vector_weight": retrieval.vector_weight,
            "keyword_weight": retrieval.keyword_weight,
        },
        "max_context_tokens": assistant.max_context_tokens,
        "max_history_messages": assistant.max_history_messages,
        "max_output_tokens": assistant.max_output_tokens,
        "status": str(assistant.status),
    }


class SqlAssistantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def _links(self, assistant_ids: Sequence[UUID]) -> dict[UUID, list[UUID]]:
        if not assistant_ids:
            return {}
        rows = await self._db.execute(
            _live_links().where(AssistantKnowledgeBaseModel.assistant_id.in_(assistant_ids))
        )
        links: dict[UUID, list[UUID]] = {}
        for assistant_id, kb_id in rows.all():
            links.setdefault(assistant_id, []).append(kb_id)
        return links

    async def _extra_models(self, assistant_ids: Sequence[UUID]) -> dict[UUID, list[UUID]]:
        if not assistant_ids:
            return {}
        rows = await self._db.execute(
            select(AssistantChatModelModel.assistant_id, AssistantChatModelModel.model_config_id).where(
                AssistantChatModelModel.assistant_id.in_(assistant_ids)
            )
        )
        extras: dict[UUID, list[UUID]] = {}
        for assistant_id, model_id in rows.all():
            extras.setdefault(assistant_id, []).append(model_id)
        return extras

    async def _build(self, rows: Sequence[AssistantModel]) -> list[Assistant]:
        ids = [row.id for row in rows]
        links_of, extras_of = await self._links(ids), await self._extra_models(ids)
        return [_assistant(row, links_of.get(row.id, []), extras_of.get(row.id, [])) for row in rows]

    async def _one(self, statement: Select[AssistantModel]) -> Assistant | None:
        row = await self._db.scalar(statement)
        if row is None:
            return None
        return (await self._build([row]))[0]

    async def _replace_models(self, assistant_id: UUID, model_ids: Sequence[UUID], *, at: datetime) -> None:
        await self._db.execute(
            delete(AssistantChatModelModel).where(
                AssistantChatModelModel.assistant_id == assistant_id,
                AssistantChatModelModel.model_config_id.not_in(model_ids),
            )
        )
        if model_ids:
            await self._db.execute(
                pg_insert(AssistantChatModelModel)
                .values(
                    [
                        {"assistant_id": assistant_id, "model_config_id": model_id, "created_at": at}
                        for model_id in model_ids
                    ]
                )
                .on_conflict_do_nothing()
            )

    async def _replace_links(self, assistant_id: UUID, kb_ids: Sequence[UUID], *, at: datetime) -> None:
        await self._db.execute(
            delete(AssistantKnowledgeBaseModel).where(
                AssistantKnowledgeBaseModel.assistant_id == assistant_id,
                AssistantKnowledgeBaseModel.knowledge_base_id.not_in(kb_ids),
            )
        )
        if kb_ids:
            await self._db.execute(
                pg_insert(AssistantKnowledgeBaseModel)
                .values(
                    [
                        {"assistant_id": assistant_id, "knowledge_base_id": kb_id, "created_at": at}
                        for kb_id in kb_ids
                    ]
                )
                .on_conflict_do_nothing()
            )

    async def add(self, assistant: Assistant) -> None:
        self._db.add(
            AssistantModel(
                id=assistant.id,
                created_by=assistant.created_by,
                created_at=assistant.created_at,
                updated_at=assistant.updated_at,
                **_assistant_values(assistant),
            )
        )
        await _flush_unique(self._db, "uq_assistants_name_active")
        await self._replace_links(assistant.id, assistant.knowledge_base_ids, at=assistant.created_at)
        await self._replace_models(assistant.id, assistant.extra_model_config_ids, at=assistant.created_at)

    async def get(self, assistant_id: UUID) -> Assistant | None:
        return await self._one(
            select(AssistantModel).where(
                AssistantModel.id == assistant_id, AssistantModel.deleted_at.is_(None)
            )
        )

    async def get_for_update(self, assistant_id: UUID) -> Assistant | None:
        return await self._one(
            select(AssistantModel)
            .where(AssistantModel.id == assistant_id, AssistantModel.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def get_by_name(self, name: str) -> Assistant | None:
        return await self._one(
            select(AssistantModel).where(AssistantModel.name == name, AssistantModel.deleted_at.is_(None))
        )

    async def update(self, assistant: Assistant, *, at: datetime) -> None:
        try:
            await self._db.execute(
                update(AssistantModel)
                .where(AssistantModel.id == assistant.id)
                .values(updated_at=at, **_assistant_values(assistant))
            )
        except IntegrityError as exc:
            if "uq_assistants_name_active" in str(exc.orig):
                raise UniqueViolationError("uq_assistants_name_active") from None
            raise
        await self._replace_links(assistant.id, assistant.knowledge_base_ids, at=at)
        await self._replace_models(assistant.id, assistant.extra_model_config_ids, at=at)

    async def mark_deleted(self, assistant_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            delete(AssistantKnowledgeBaseModel).where(
                AssistantKnowledgeBaseModel.assistant_id == assistant_id
            )
        )
        await self._db.execute(
            update(AssistantModel)
            .where(AssistantModel.id == assistant_id, AssistantModel.deleted_at.is_(None))
            .values(deleted_at=at, updated_at=at)
        )

    async def page(
        self, page: PageRequest, *, usable_by: UUID | None, all_knowledge_bases: bool
    ) -> Page[Assistant]:
        statement = select(AssistantModel).where(AssistantModel.deleted_at.is_(None))
        if usable_by is not None:
            links = _live_links().subquery()
            statement = statement.where(
                AssistantModel.status == str(AssistantStatus.ACTIVE),
                exists().where(links.c.assistant_id == AssistantModel.id),
            )
            if not all_knowledge_bases:
                granted = select(KnowledgeBaseAccessModel.knowledge_base_id).where(
                    or_(
                        KnowledgeBaseAccessModel.user_id == usable_by,
                        KnowledgeBaseAccessModel.group_id.in_(_groups_of(usable_by)),
                    )
                )
                statement = statement.where(
                    ~exists().where(
                        links.c.assistant_id == AssistantModel.id, links.c.knowledge_base_id.not_in(granted)
                    )
                )
        result = await paginate(self._db, statement, AssistantModel, page, lambda row: row)
        return Page(items=await self._build(result.items), next_cursor=result.next_cursor)

    async def get_many(self, assistant_ids: Sequence[UUID]) -> list[Assistant]:
        if not assistant_ids:
            return []
        rows = list(
            (
                await self._db.scalars(
                    select(AssistantModel).where(
                        AssistantModel.id.in_(assistant_ids), AssistantModel.deleted_at.is_(None)
                    )
                )
            ).all()
        )
        return await self._build(rows)

    async def names(self, assistant_ids: Sequence[UUID]) -> dict[UUID, str]:
        if not assistant_ids:
            return {}
        rows = await self._db.execute(
            select(AssistantModel.id, AssistantModel.name).where(AssistantModel.id.in_(assistant_ids))
        )
        return {assistant_id: str(name) for assistant_id, name in rows.all()}

    async def count_using_model(self, config_id: UUID) -> int:
        count = await self._db.scalar(
            select(func.count())
            .select_from(AssistantModel)
            .where(AssistantModel.model_config_id == config_id, AssistantModel.deleted_at.is_(None))
        )
        return int(count or 0)

    async def count_using_provider(self, provider_id: UUID) -> int:
        count = await self._db.scalar(
            select(func.count())
            .select_from(AssistantModel)
            .join(ModelConfigModel, ModelConfigModel.id == AssistantModel.model_config_id)
            .where(ModelConfigModel.provider_id == provider_id, AssistantModel.deleted_at.is_(None))
        )
        return int(count or 0)


def _data_source(row: DataSourceModel) -> DataSource:
    return DataSource(
        id=row.id,
        type=DataSourceType(row.type),
        name=row.name,
        status=DataSourceStatus(row.status),
        owner_knowledge_base_id=row.owner_knowledge_base_id,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
        config={str(key): str(value) for key, value in row.config.items()},
        sync_cursor=row.sync_cursor,
        sync_interval_minutes=row.sync_interval_minutes,
        next_sync_at=row.next_sync_at,
        last_sync_at=row.last_sync_at,
        last_reconciled_at=row.last_reconciled_at,
        last_sync_status=SyncOutcome(row.last_sync_status) if row.last_sync_status else None,
        last_error=row.last_error,
    )


class SqlDataSourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, source: DataSource) -> None:
        self._db.add(
            DataSourceModel(
                id=source.id,
                type=str(source.type),
                name=source.name,
                status=str(source.status),
                owner_knowledge_base_id=source.owner_knowledge_base_id,
                config=dict(source.config),
                sync_interval_minutes=source.sync_interval_minutes,
                created_by=source.created_by,
                created_at=source.created_at,
                updated_at=source.updated_at,
            )
        )
        await self._db.flush()

    async def attach(self, kb_id: UUID, source_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            pg_insert(KnowledgeBaseSourceModel)
            .values(knowledge_base_id=kb_id, data_source_id=source_id, created_at=at)
            .on_conflict_do_nothing()
        )

    async def upload_source_of(self, kb_id: UUID) -> DataSource | None:
        row = await self._db.scalar(
            select(DataSourceModel).where(
                DataSourceModel.owner_knowledge_base_id == kb_id,
                DataSourceModel.type == str(DataSourceType.UPLOAD),
                DataSourceModel.deleted_at.is_(None),
            )
        )
        return _data_source(row) if row is not None else None

    async def rename(self, source_id: UUID, name: str, *, at: datetime) -> None:
        await self._db.execute(
            update(DataSourceModel).where(DataSourceModel.id == source_id).values(name=name, updated_at=at)
        )

    async def mark_deleted(self, source_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            update(DataSourceModel)
            .where(DataSourceModel.id == source_id, DataSourceModel.deleted_at.is_(None))
            .values(deleted_at=at, updated_at=at)
        )

    async def get(self, source_id: UUID) -> DataSource | None:
        row = await self._db.get(DataSourceModel, source_id)
        return _data_source(row) if row is not None else None

    async def linked_to(self, kb_id: UUID) -> list[DataSource]:
        rows = await self._db.scalars(
            select(DataSourceModel)
            .join(KnowledgeBaseSourceModel, KnowledgeBaseSourceModel.data_source_id == DataSourceModel.id)
            .where(KnowledgeBaseSourceModel.knowledge_base_id == kb_id, DataSourceModel.deleted_at.is_(None))
            .order_by(DataSourceModel.id)
        )
        return [_data_source(row) for row in rows]

    async def get_for_update(self, source_id: UUID) -> DataSource | None:
        row = await self._db.scalar(
            select(DataSourceModel)
            .where(DataSourceModel.id == source_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _data_source(row) if row is not None else None

    async def save(self, source: DataSource, *, at: datetime) -> None:
        await self._db.execute(
            update(DataSourceModel)
            .where(DataSourceModel.id == source.id)
            .values(
                name=source.name,
                status=str(source.status),
                config=dict(source.config),
                sync_cursor=source.sync_cursor,
                sync_interval_minutes=source.sync_interval_minutes,
                next_sync_at=source.next_sync_at,
                last_sync_at=source.last_sync_at,
                last_reconciled_at=source.last_reconciled_at,
                last_sync_status=str(source.last_sync_status) if source.last_sync_status else None,
                last_error=source.last_error,
                updated_at=at,
            )
        )
        source.updated_at = at

    async def knowledge_base_of(self, source_ids: Sequence[UUID]) -> dict[UUID, UUID]:
        if not source_ids:
            return {}
        rows = await self._db.execute(
            select(KnowledgeBaseSourceModel.data_source_id, KnowledgeBaseSourceModel.knowledge_base_id).where(
                KnowledgeBaseSourceModel.data_source_id.in_(list(source_ids))
            )
        )
        return {row[0]: row[1] for row in rows}

    async def page(
        self, page: PageRequest, *, visible_to: UUID | None, knowledge_base_id: UUID | None = None
    ) -> Page[DataSource]:
        live_kbs = select(KnowledgeBaseModel.id).where(KnowledgeBaseModel.deleted_at.is_(None))
        if knowledge_base_id is not None:
            live_kbs = live_kbs.where(KnowledgeBaseModel.id == knowledge_base_id)
        if visible_to is not None:
            granted = select(KnowledgeBaseAccessModel.knowledge_base_id).where(
                or_(
                    KnowledgeBaseAccessModel.user_id == visible_to,
                    KnowledgeBaseAccessModel.group_id.in_(_groups_of(visible_to)),
                )
            )
            live_kbs = live_kbs.where(KnowledgeBaseModel.id.in_(granted))
        linked = select(KnowledgeBaseSourceModel.data_source_id).where(
            KnowledgeBaseSourceModel.knowledge_base_id.in_(live_kbs)
        )
        statement = select(DataSourceModel).where(
            DataSourceModel.deleted_at.is_(None), DataSourceModel.id.in_(linked)
        )
        return await paginate(self._db, statement, DataSourceModel, page, _data_source)

    async def due_for_sync(self, now: datetime, *, limit: int) -> list[UUID]:
        active_job = exists().where(
            SyncJobModel.data_source_id == DataSourceModel.id,
            SyncJobModel.status.in_((str(JobStatus.QUEUED), str(JobStatus.RUNNING))),
        )
        rows = await self._db.scalars(
            select(DataSourceModel.id)
            .where(
                DataSourceModel.status == str(DataSourceStatus.ACTIVE),
                DataSourceModel.deleted_at.is_(None),
                DataSourceModel.next_sync_at.is_not(None),
                DataSourceModel.next_sync_at <= now,
                ~active_job,
            )
            .order_by(DataSourceModel.next_sync_at)
            .limit(limit)
        )
        return list(rows)

    async def detach(self, source_id: UUID) -> None:
        await self._db.execute(
            delete(KnowledgeBaseSourceModel).where(KnowledgeBaseSourceModel.data_source_id == source_id)
        )


def _document(row: DocumentModel) -> Document:
    return Document(
        id=row.id,
        data_source_id=row.data_source_id,
        external_id=row.external_id,
        filename=row.filename,
        mime_type=row.mime_type,
        processing_status=DocumentStatus(row.processing_status),
        current_version_id=row.current_version_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
        deletion_reason=DeletionReason(row.deletion_reason) if row.deletion_reason else None,
        purged_at=row.purged_at,
        source_metadata={str(key): str(value) for key, value in row.source_metadata.items()},
        external_etag=row.external_etag,
    )


def _version(row: DocumentVersionModel) -> DocumentVersion:
    return DocumentVersion(
        id=row.id,
        document_id=row.document_id,
        version_number=row.version_number,
        checksum_sha256=row.checksum_sha256,
        mime_type=row.mime_type,
        size_bytes=row.size_bytes,
        storage_key=row.storage_key,
        status=VersionStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        page_count=row.page_count,
        external_version=row.external_version,
        extracted_storage_key=row.extracted_storage_key,
        parser=row.parser,
        error_code=row.error_code,
        active_chunk_set=row.active_chunk_set,
        processed_at=row.processed_at,
        extraction_revision=row.extraction_revision,
    )


class SqlDocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, document: Document) -> None:
        self._db.add(
            DocumentModel(
                id=document.id,
                data_source_id=document.data_source_id,
                external_id=document.external_id,
                filename=document.filename,
                mime_type=document.mime_type,
                processing_status=str(document.processing_status),
                source_metadata=dict(document.source_metadata),
                external_etag=document.external_etag,
                created_at=document.created_at,
                updated_at=document.updated_at,
            )
        )
        await self._db.flush()

    async def get(self, document_id: UUID) -> Document | None:
        row = await self._db.get(DocumentModel, document_id, populate_existing=True)
        return _document(row) if row is not None else None

    async def get_for_update(self, document_id: UUID) -> Document | None:
        row = await self._db.get(DocumentModel, document_id, with_for_update=True, populate_existing=True)
        return _document(row) if row is not None else None

    async def page(self, query: DocumentQuery, page: PageRequest) -> Page[Document]:
        statement = select(DocumentModel).where(
            DocumentModel.data_source_id.in_(query.source_ids), DocumentModel.deleted_at.is_(None)
        )
        if query.status is not None:
            statement = statement.where(DocumentModel.processing_status == str(query.status))
        if query.search:
            statement = statement.where(_search(query.search, DocumentModel.filename))
        return await paginate(self._db, statement, DocumentModel, page, _document)

    async def with_excess_outdated(self, keep: int, *, limit: int) -> list[UUID]:
        outdated = (
            select(DocumentVersionModel.document_id)
            .where(DocumentVersionModel.status == str(VersionStatus.OUTDATED))
            .group_by(DocumentVersionModel.document_id)
            .having(func.count() > keep)
        )
        leftover = select(DocumentVersionModel.document_id).where(
            DocumentVersionModel.status == str(VersionStatus.DELETED)
        )
        rows = await self._db.scalars(
            select(DocumentModel.id)
            .where(
                DocumentModel.deleted_at.is_(None),
                DocumentModel.id.in_(union(outdated, leftover).scalar_subquery()),
            )
            .order_by(DocumentModel.id)
            .limit(limit)
        )
        return list(rows)

    async def mark_versions_deleted(self, version_ids: Sequence[UUID], *, at: datetime) -> None:
        if not version_ids:
            return
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.id.in_(version_ids))
            .values(status=str(VersionStatus.DELETED), active_chunk_set=None, updated_at=at)
        )

    async def delete_versions(self, version_ids: Sequence[UUID]) -> int:
        if not version_ids:
            return 0
        result = await self._db.execute(
            delete(DocumentVersionModel).where(
                DocumentVersionModel.id.in_(version_ids),
                DocumentVersionModel.status == str(VersionStatus.DELETED),
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def versions(self, document_id: UUID) -> list[DocumentVersion]:
        rows = await self._db.scalars(
            select(DocumentVersionModel)
            .where(DocumentVersionModel.document_id == document_id)
            .order_by(DocumentVersionModel.version_number.desc())
        )
        return [_version(row) for row in rows]

    async def latest_versions(self, document_ids: Sequence[UUID]) -> dict[UUID, DocumentVersion]:
        if not document_ids:
            return {}
        newest = (
            select(
                DocumentVersionModel.document_id,
                func.max(DocumentVersionModel.version_number).label("version_number"),
            )
            .where(DocumentVersionModel.document_id.in_(document_ids))
            .group_by(DocumentVersionModel.document_id)
            .subquery()
        )
        rows = await self._db.scalars(
            select(DocumentVersionModel).join(
                newest,
                (newest.c.document_id == DocumentVersionModel.document_id)
                & (newest.c.version_number == DocumentVersionModel.version_number),
            )
        )
        return {row.document_id: _version(row) for row in rows}

    async def live_in_sources_for_update(self, source_ids: Sequence[UUID]) -> list[Document]:
        if not source_ids:
            return []
        rows = await self._db.scalars(
            select(DocumentModel)
            .where(DocumentModel.data_source_id.in_(source_ids), DocumentModel.deleted_at.is_(None))
            .order_by(DocumentModel.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_document(row) for row in rows]

    async def mark_deleted_in_source(
        self, source_id: UUID, reason: DeletionReason, *, at: datetime
    ) -> list[UUID]:
        rows = await self._db.scalars(
            update(DocumentModel)
            .where(DocumentModel.data_source_id == source_id, DocumentModel.deleted_at.is_(None))
            .values(deleted_at=at, deletion_reason=str(reason), updated_at=at)
            .returning(DocumentModel.id)
        )
        return sorted(rows)

    async def mark_deleted(self, document_id: UUID, reason: DeletionReason, *, at: datetime) -> None:
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id, DocumentModel.deleted_at.is_(None))
            .values(deleted_at=at, deletion_reason=str(reason), updated_at=at)
        )

    async def reset_version(self, version_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            update(DocumentVersionModel)
            .where(
                DocumentVersionModel.id == version_id,
                DocumentVersionModel.status == str(VersionStatus.FAILED),
            )
            .values(
                status=str(VersionStatus.PENDING),
                error_code=None,
                error_message=None,
                processed_at=None,
                updated_at=at,
            )
        )

    async def deleted_unpurged(self, *, deleted_before: datetime, limit: int) -> list[UUID]:
        rows = await self._db.scalars(
            select(DocumentModel.id)
            .where(
                DocumentModel.deleted_at.is_not(None),
                DocumentModel.deleted_at < deleted_before,
                DocumentModel.purged_at.is_(None),
            )
            .order_by(DocumentModel.deleted_at)
            .limit(limit)
        )
        return list(rows)

    async def mark_purged(self, document_id: UUID, *, at: datetime) -> None:
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.document_id == document_id)
            .values(status=str(VersionStatus.DELETED), active_chunk_set=None, updated_at=at)
        )
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id, DocumentModel.deleted_at.is_not(None))
            .values(purged_at=at, updated_at=at)
        )

    async def add_version(self, version: DocumentVersion) -> None:
        self._db.add(
            DocumentVersionModel(
                id=version.id,
                document_id=version.document_id,
                version_number=version.version_number,
                checksum_sha256=version.checksum_sha256,
                mime_type=version.mime_type,
                size_bytes=version.size_bytes,
                storage_key=version.storage_key,
                external_version=version.external_version,
                status=str(version.status),
                created_at=version.created_at,
                updated_at=version.updated_at,
            )
        )
        await self._db.flush()

    async def get_version(self, version_id: UUID) -> DocumentVersion | None:
        row = await self._db.get(DocumentVersionModel, version_id, populate_existing=True)
        return _version(row) if row is not None else None

    async def live_by_external_id(
        self, source_id: UUID, external_id: str, *, lock: bool = False
    ) -> Document | None:
        statement = select(DocumentModel).where(
            DocumentModel.data_source_id == source_id,
            DocumentModel.external_id == external_id,
            DocumentModel.deleted_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        row = await self._db.scalar(statement.execution_options(populate_existing=True))
        return _document(row) if row is not None else None

    async def live_external_ids(self, source_id: UUID) -> dict[str, UUID]:
        rows = await self._db.execute(
            select(DocumentModel.external_id, DocumentModel.id).where(
                DocumentModel.data_source_id == source_id, DocumentModel.deleted_at.is_(None)
            )
        )
        return {str(external_id): document_id for external_id, document_id in rows}

    async def version_with_checksum(
        self, document_id: UUID, checksum_sha256: bytes
    ) -> DocumentVersion | None:
        row = await self._db.scalar(
            select(DocumentVersionModel)
            .where(
                DocumentVersionModel.document_id == document_id,
                DocumentVersionModel.checksum_sha256 == checksum_sha256,
            )
            .execution_options(populate_existing=True)
        )
        return _version(row) if row is not None else None

    async def update_source_fields(
        self,
        document_id: UUID,
        *,
        filename: str,
        external_etag: str | None,
        source_metadata: Mapping[str, str],
        at: datetime,
    ) -> None:
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(
                filename=filename,
                external_etag=external_etag,
                source_metadata=dict(source_metadata),
                updated_at=at,
            )
        )

    async def has_ancestor(self, source_id: UUID, folder_id: str, *, outside: str | None = None) -> bool:
        path = DocumentModel.source_metadata["ancestors"].astext
        conditions = [
            DocumentModel.data_source_id == source_id,
            DocumentModel.deleted_at.is_(None),
            path.like(f"%/{escape_like(folder_id)}/%", escape="\\"),
        ]
        if outside is not None:
            conditions.append(path.not_like(f"{escape_like(outside)}%", escape="\\"))
        return bool(await self._db.scalar(select(exists().where(*conditions))))

    async def set_status(self, document_id: UUID, status: DocumentStatus, *, at: datetime) -> None:
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(processing_status=str(status), updated_at=at)
        )

    async def set_mime_type(
        self, document_id: UUID, version_id: UUID, mime_type: str, *, at: datetime
    ) -> None:
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(mime_type=mime_type, updated_at=at)
        )
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.id == version_id)
            .values(mime_type=mime_type, updated_at=at)
        )

    async def fail_version(
        self, version_id: UUID, *, error_code: str, error_message: str, at: datetime
    ) -> None:
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.id == version_id)
            .values(
                status=str(VersionStatus.FAILED),
                error_code=error_code,
                error_message=error_message[:500],
                processed_at=at,
                updated_at=at,
            )
        )

    async def record_extraction(
        self,
        version_id: UUID,
        *,
        extracted_storage_key: str,
        parser: str,
        page_count: int | None,
        at: datetime,
    ) -> None:
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.id == version_id)
            .values(
                extracted_storage_key=extracted_storage_key,
                parser=parser[:100],
                page_count=page_count,
                # An indexed version parsed again (ADR-036) stays searchable until its new chunks replace
                # the old ones.
                status=case(
                    (DocumentVersionModel.status == str(VersionStatus.READY), str(VersionStatus.READY)),
                    else_=str(VersionStatus.PROCESSING),
                ),
                updated_at=at,
            )
        )

    async def activate_version(
        self,
        document_id: UUID,
        version_id: UUID,
        *,
        chunk_set: int,
        extraction_revision: int,
        at: datetime,
    ) -> UUID | None:
        document = await self._db.get(
            DocumentModel, document_id, with_for_update=True, populate_existing=True
        )
        if document is None:
            return None
        previous = document.current_version_id if document.current_version_id != version_id else None
        await self._db.execute(
            update(DocumentVersionModel)
            .where(DocumentVersionModel.id == version_id)
            .values(
                status=str(VersionStatus.READY),
                active_chunk_set=chunk_set,
                extraction_revision=extraction_revision,
                error_code=None,
                error_message=None,
                processed_at=at,
                updated_at=at,
            )
        )
        if previous is not None:
            await self._db.execute(
                update(DocumentVersionModel)
                .where(DocumentVersionModel.id == previous)
                .values(status=str(VersionStatus.OUTDATED), updated_at=at)
            )
        await self._db.execute(
            update(DocumentModel)
            .where(DocumentModel.id == document_id)
            .values(
                current_version_id=version_id, processing_status=str(DocumentStatus.INDEXED), updated_at=at
            )
        )
        return previous


class SqlChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def chunk_sets(self, version_id: UUID) -> list[int]:
        rows = await self._db.scalars(
            select(DocumentChunkModel.chunk_set)
            .where(DocumentChunkModel.document_version_id == version_id)
            .distinct()
            .order_by(DocumentChunkModel.chunk_set)
        )
        return list(rows)

    async def add_chunks(
        self,
        *,
        document_id: UUID,
        version_id: UUID,
        data_source_id: UUID,
        chunk_set: int,
        drafts: Sequence[ChunkDraft],
    ) -> None:
        for start in range(0, len(drafts), 500):
            batch = drafts[start : start + 500]
            await self._db.execute(
                pg_insert(DocumentChunkModel)
                .values(
                    [
                        {
                            "id": new_id(),
                            "document_id": document_id,
                            "document_version_id": version_id,
                            "data_source_id": data_source_id,
                            "chunk_set": chunk_set,
                            "chunk_index": draft.index,
                            "content": draft.content,
                            "content_hash": draft.content_hash,
                            "token_count": draft.token_count,
                            "page_start": draft.page_start,
                            "page_end": draft.page_end,
                            "section_path": list(draft.section_path) or None,
                            "sheet_name": draft.sheet_name,
                            "row_start": draft.row_start,
                            "row_end": draft.row_end,
                        }
                        for draft in batch
                    ]
                )
                .on_conflict_do_nothing(index_elements=["document_version_id", "chunk_set", "chunk_index"])
            )

    async def count(self, version_id: UUID, chunk_set: int) -> int:
        value = await self._db.scalar(
            select(func.count())
            .select_from(DocumentChunkModel)
            .where(
                DocumentChunkModel.document_version_id == version_id,
                DocumentChunkModel.chunk_set == chunk_set,
            )
        )
        return int(value or 0)

    async def without_embedding(
        self, version_id: UUID, chunk_set: int, profile_id: UUID, *, limit: int
    ) -> list[ChunkToEmbed]:
        embedded = (
            select(EmbeddingModel.id)
            .where(
                EmbeddingModel.chunk_id == DocumentChunkModel.id,
                EmbeddingModel.embedding_config_id == profile_id,
            )
            .exists()
        )
        rows = await self._db.execute(
            select(DocumentChunkModel.id, DocumentChunkModel.content)
            .where(
                DocumentChunkModel.document_version_id == version_id,
                DocumentChunkModel.chunk_set == chunk_set,
                ~embedded,
            )
            .order_by(DocumentChunkModel.chunk_index)
            .limit(limit)
        )
        return [ChunkToEmbed(id=row.id, content=row.content) for row in rows]

    async def add_embeddings(
        self,
        *,
        profile_id: UUID,
        version_id: UUID,
        data_source_id: UUID,
        dimensions: int,
        embeddings: Sequence[NewEmbedding],
    ) -> None:
        if not embeddings:
            return
        await self._db.execute(
            pg_insert(EmbeddingModel)
            .values(
                [
                    {
                        "id": new_id(),
                        "chunk_id": item.chunk_id,
                        "embedding_config_id": profile_id,
                        "document_version_id": version_id,
                        "data_source_id": data_source_id,
                        "dimensions": dimensions,
                        "embedding": cast(vector_literal(item.vector), Vector()),
                    }
                    for item in embeddings
                ]
            )
            .on_conflict_do_nothing(index_elements=["chunk_id", "embedding_config_id"])
        )

    async def embedding_count(self, version_id: UUID, chunk_set: int, profile_id: UUID) -> int:
        value = await self._db.scalar(
            select(func.count())
            .select_from(EmbeddingModel)
            .join(DocumentChunkModel, DocumentChunkModel.id == EmbeddingModel.chunk_id)
            .where(
                EmbeddingModel.embedding_config_id == profile_id,
                DocumentChunkModel.document_version_id == version_id,
                DocumentChunkModel.chunk_set == chunk_set,
            )
        )
        return int(value or 0)

    async def delete_for_document(self, document_id: UUID) -> int:
        result = await self._db.execute(
            delete(DocumentChunkModel).where(DocumentChunkModel.document_id == document_id)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def delete_for_versions(self, version_ids: Sequence[UUID]) -> int:
        if not version_ids:
            return 0
        result = await self._db.execute(
            delete(DocumentChunkModel).where(DocumentChunkModel.document_version_id.in_(version_ids))
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def delete_inactive_sets(self, *, limit: int) -> int:
        busy = exists().where(
            IngestionJobModel.document_id == DocumentChunkModel.document_id,
            IngestionJobModel.status.in_((str(JobStatus.QUEUED), str(JobStatus.RUNNING))),
        )
        stale = (
            select(DocumentChunkModel.id)
            .join(DocumentVersionModel, DocumentVersionModel.id == DocumentChunkModel.document_version_id)
            .where(
                DocumentVersionModel.status.in_((str(VersionStatus.READY), str(VersionStatus.OUTDATED))),
                DocumentChunkModel.chunk_set.is_distinct_from(DocumentVersionModel.active_chunk_set),
                ~busy,
            )
            .limit(limit)
        )
        result = await self._db.execute(
            delete(DocumentChunkModel).where(DocumentChunkModel.id.in_(stale.scalar_subquery()))
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def around(
        self, document_id: UUID, version_id: UUID, chunk_id: UUID, *, neighbours: int
    ) -> ChunkNeighbourhood | None:
        row = await self._db.scalar(
            select(DocumentChunkModel).where(
                DocumentChunkModel.id == chunk_id,
                DocumentChunkModel.document_id == document_id,
                DocumentChunkModel.document_version_id == version_id,
            )
        )
        if row is None:
            return None
        first, last = row.chunk_index - neighbours, row.chunk_index + neighbours
        rows = await self._db.scalars(
            select(DocumentChunkModel)
            .where(
                DocumentChunkModel.document_version_id == version_id,
                DocumentChunkModel.chunk_set == row.chunk_set,
                DocumentChunkModel.chunk_index.between(first, last),
                DocumentChunkModel.id != row.id,
            )
            .order_by(DocumentChunkModel.chunk_index)
        )
        others = [_stored_chunk(other) for other in rows.all()]
        return ChunkNeighbourhood(
            chunk=_stored_chunk(row),
            before=tuple(c for c in others if c.chunk_index < row.chunk_index),
            after=tuple(c for c in others if c.chunk_index > row.chunk_index),
        )


def _stored_chunk(row: DocumentChunkModel) -> StoredChunk:
    return StoredChunk(
        id=row.id,
        chunk_index=row.chunk_index,
        content=row.content,
        page_start=row.page_start,
        page_end=row.page_end,
        section_path=tuple(row.section_path or ()),
        sheet_name=row.sheet_name,
        row_start=row.row_start,
        row_end=row.row_end,
    )


def _job(row: IngestionJobModel) -> IngestionJob:
    return IngestionJob(
        id=row.id,
        document_id=row.document_id,
        document_version_id=row.document_version_id,
        kind=JobKind(row.kind),
        status=JobStatus(row.status),
        stage=JobStage(row.stage),
        idempotency_key=row.idempotency_key,
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        requested_by=row.requested_by,
        queued_at=row.queued_at,
        result=JobResult(row.result) if row.result else None,
        error_code=row.error_code,
        error_message=row.error_message,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


class SqlIngestionJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def add(self, job: IngestionJob) -> None:
        self._db.add(
            IngestionJobModel(
                id=job.id,
                document_id=job.document_id,
                document_version_id=job.document_version_id,
                kind=str(job.kind),
                status=str(job.status),
                stage=str(job.stage),
                idempotency_key=job.idempotency_key,
                attempt=job.attempt,
                max_attempts=job.max_attempts,
                requested_by=job.requested_by,
                queued_at=job.queued_at,
            )
        )
        await _flush_unique(self._db, "uq_ingestion_jobs_idempotency_key")

    async def get(self, job_id: UUID) -> IngestionJob | None:
        row = await self._db.get(IngestionJobModel, job_id, populate_existing=True)
        return _job(row) if row is not None else None

    async def get_for_update(self, job_id: UUID) -> IngestionJob | None:
        row = await self._db.scalar(
            select(IngestionJobModel)
            .where(IngestionJobModel.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _job(row) if row is not None else None

    async def save(self, job: IngestionJob) -> None:
        await self._db.execute(
            update(IngestionJobModel)
            .where(IngestionJobModel.id == job.id)
            .values(
                status=str(job.status),
                stage=str(job.stage),
                result=str(job.result) if job.result else None,
                attempt=job.attempt,
                error_code=job.error_code,
                error_message=job.error_message[:500] if job.error_message else None,
                started_at=job.started_at,
                finished_at=job.finished_at,
                updated_at=func.now(),
            )
        )

    async def set_task_id(self, job_id: UUID, task_id: str | None) -> None:
        await self._db.execute(
            update(IngestionJobModel)
            .where(IngestionJobModel.id == job_id)
            .values(celery_task_id=task_id, updated_at=func.now())
        )

    async def cancel_unfinished(self, document_ids: Sequence[UUID], code: str, *, at: datetime) -> int:
        if not document_ids:
            return 0
        rows = await self._db.scalars(
            update(IngestionJobModel)
            .where(
                IngestionJobModel.document_id.in_(document_ids),
                IngestionJobModel.status.in_((str(JobStatus.QUEUED), str(JobStatus.RUNNING))),
            )
            .values(
                status=str(JobStatus.CANCELLED),
                error_code=code,
                error_message=None,
                finished_at=at,
                updated_at=at,
            )
            .returning(IngestionJobModel.id)
        )
        return len(list(rows))

    async def unfinished_for_documents(self, document_ids: Sequence[UUID]) -> set[UUID]:
        if not document_ids:
            return set()
        rows = await self._db.scalars(
            select(IngestionJobModel.document_id).where(
                IngestionJobModel.document_id.in_(document_ids),
                IngestionJobModel.status.in_((str(JobStatus.QUEUED), str(JobStatus.RUNNING))),
                IngestionJobModel.kind != str(JobKind.EMBED),
            )
        )
        return set(rows)

    async def unfinished_for_document(self, document_id: UUID) -> list[IngestionJob]:
        rows = await self._db.scalars(
            select(IngestionJobModel)
            .where(
                IngestionJobModel.document_id == document_id,
                IngestionJobModel.status.in_((str(JobStatus.QUEUED), str(JobStatus.RUNNING))),
            )
            .order_by(IngestionJobModel.queued_at, IngestionJobModel.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_job(row) for row in rows]

    async def page(self, query: JobQuery, page: PageRequest) -> Page[IngestionJob]:
        statement = select(IngestionJobModel)
        if query.status is not None:
            statement = statement.where(IngestionJobModel.status == str(query.status))
        if query.source_ids is not None:
            statement = statement.where(
                IngestionJobModel.document_id.in_(
                    select(DocumentModel.id).where(DocumentModel.data_source_id.in_(query.source_ids))
                )
            )
        return await paginate(self._db, statement, IngestionJobModel, page, _job)

    async def unpublished(self, *, idle_since: datetime, limit: int) -> list[IngestionJob]:
        rows = await self._db.scalars(
            select(IngestionJobModel)
            .where(
                IngestionJobModel.status == str(JobStatus.QUEUED),
                IngestionJobModel.celery_task_id.is_(None),
                IngestionJobModel.updated_at < idle_since,
            )
            .order_by(IngestionJobModel.updated_at)
            .limit(limit)
        )
        return [_job(row) for row in rows]


class SqlAlchemyUnitOfWork:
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

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        session = self._session_factory()
        await session.begin()
        self._session = session
        self.users = SqlUserRepository(session)
        self.roles = SqlRoleRepository(session)
        self.groups = SqlGroupRepository(session)
        self.activations = SqlActivationTokenRepository(session)
        self.password_resets = SqlPasswordResetTokenRepository(session)
        self.sessions = SqlSessionRepository(session)
        self.identities = SqlIdentityRepository(session)
        self.instance = SqlInstanceStateRepository(session)
        self.mail_settings = SqlMailSettingsRepository(session)
        self.connector_settings = SqlConnectorSettingsRepository(session)
        self.application_settings = SqlApplicationSettingsRepository(session)
        self.secrets = SqlSecretRepository(session)
        self.providers = SqlProviderRepository(session)
        self.models = SqlModelConfigRepository(session)
        self.embedding_profiles = SqlEmbeddingProfileRepository(session)
        self.embedding_migrations = SqlEmbeddingMigrationRepository(session)
        self.local_models = SqlLocalModelRepository(session)
        self.knowledge_bases = SqlKnowledgeBaseRepository(session)
        self.assistants = SqlAssistantRepository(session)
        self.conversations = SqlConversationRepository(session)
        self.messages = SqlMessageRepository(session)
        self.generation_runs = SqlGenerationRunRepository(session)
        self.data_sources = SqlDataSourceRepository(session)
        self.source_credentials = SqlSourceCredentialRepository(session)
        self.sync_jobs = SqlSyncJobRepository(session)
        self.documents = SqlDocumentRepository(session)
        self.ingestion_jobs = SqlIngestionJobRepository(session)
        self.chunks = SqlChunkRepository(session)
        self.search = SqlChunkSearch(session)
        self.audit = SqlAuditLog(session)
        self.usage = SqlUsageRepository(session)
        self.usage_limits = SqlUsageLimitRepository(session)
        self.notifications = SqlNotificationRepository(session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self._session
        self._session = None
        if session is None:
            return
        try:
            if session.in_transaction():
                await session.rollback()
        finally:
            await session.close()

    async def commit(self) -> None:
        if self._session is None:
            raise RuntimeError("unit of work is not active")
        await self._session.commit()


class SqlAlchemyUnitOfWorkFactory:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)

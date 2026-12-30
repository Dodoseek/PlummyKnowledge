"""Audit log entries (DATABASE_SCHEMA.md §7.3, SECURITY_MODEL.md §14)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class ActorType(StrEnum):
    USER = "user"
    ANONYMOUS = "anonymous"
    SYSTEM = "system"  # server-side CLI
    WORKER = "worker"


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"


class AuditAction(StrEnum):
    SETUP_TOKEN_ISSUED = "setup.token_issued"  # noqa: S105 - an event name, not a secret
    SETUP_COMPLETED = "setup.completed"
    SETUP_INITIALIZE_REJECTED = "setup.initialize.rejected"
    # The setup wizard (ADR-028 §6).
    SETUP_STEP_REJECTED = "setup.step.rejected"
    SETUP_ORGANIZATION_SET = "setup.organization_set"
    SETUP_MAIL_SAVED = "setup.mail_saved"
    SETUP_MAIL_TESTED = "setup.mail_tested"
    SETUP_ADMINISTRATOR_SET = "setup.administrator_set"
    SETUP_CODE_SENT = "setup.code_sent"
    SETUP_CODE_REJECTED = "setup.code_rejected"
    # Outgoing mail (ADR-028 §6): settings changed and tested on the administration page, messages sent.
    MAIL_SETTINGS_UPDATED = "mail.settings_updated"
    MAIL_TESTED = "mail.tested"
    MAIL_SENT = "mail.sent"
    MAIL_FAILED = "mail.failed"
    # OAuth clients of the connectors typed on the settings page (ADR-034 §2).
    CONNECTORS_SETTINGS_UPDATED = "connectors.settings_updated"
    CONNECTORS_SETTINGS_DELETED = "connectors.settings_deleted"
    AUTH_LOGIN_SUCCEEDED = "auth.login.succeeded"
    AUTH_LOGIN_FAILED = "auth.login.failed"
    AUTH_LOGOUT = "auth.logout"
    ADMIN_CREATED_VIA_CLI = "admin.created_via_cli"
    ADMIN_PASSWORD_RESET_VIA_CLI = "admin.password_reset_via_cli"  # noqa: S105 - an event name
    AUTH_SESSION_REVOKED = "auth.session.revoked"
    AUTH_SESSION_REVOKED_BY_ADMIN = "auth.session.revoked_by_admin"
    AUTH_PASSWORD_CHANGED = "auth.password.changed"  # noqa: S105 - an event name
    AUTH_PASSWORD_RESET_REQUESTED = "auth.password.reset_requested"  # noqa: S105 - an event name
    AUTH_PASSWORD_RESET = "auth.password.reset"  # noqa: S105 - an event name
    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DISABLED = "user.disabled"
    USER_DELETED = "user.deleted"
    USER_ACTIVATED = "user.activated"
    USER_ACTIVATION_REISSUED = "user.activation.reissued"
    USER_ACTIVATION_REJECTED = "user.activation.rejected"
    USER_IDENTITY_LINKED = "user.identity.linked"
    USER_IDENTITY_UNLINKED = "user.identity.unlinked"
    ROLE_ASSIGNED = "role.assigned"
    ROLE_REVOKED = "role.revoked"
    GROUP_CREATED = "group.created"
    GROUP_UPDATED = "group.updated"
    GROUP_DELETED = "group.deleted"
    GROUP_MEMBERS_CHANGED = "group.members.changed"
    SECRETS_ROTATED = "secrets.rotated"
    PROVIDER_CREATED = "provider.created"
    PROVIDER_UPDATED = "provider.updated"
    PROVIDER_DELETED = "provider.deleted"
    PROVIDER_SECRET_ROTATED = "provider.secret.rotated"  # noqa: S105 - an event name, not a secret
    PROVIDER_TESTED = "provider.tested"
    # Billing API of the provider (ADR-031 §6); never amounts or keys in details.
    PROVIDER_BILLING_KEY_SET = "provider.billing.key_set"
    PROVIDER_BILLING_UPDATED = "provider.billing.updated"
    PROVIDER_BILLING_REMOVED = "provider.billing.removed"
    PROVIDER_BILLING_SYNCED = "provider.billing.synced"
    MODEL_CREATED = "model.created"
    MODEL_UPDATED = "model.updated"
    MODEL_DELETED = "model.deleted"
    EMBEDDING_PROFILE_CREATED = "embedding_profile.created"
    EMBEDDING_PROFILE_UPDATED = "embedding_profile.updated"
    EMBEDDING_PROFILE_VECTORS_DELETED = "embedding_profile.vectors_deleted"
    EMBEDDING_PROVIDER_ACTIVATED = "embedding_provider.activated"  # the default for new knowledge bases
    LOCAL_MODEL_DOWNLOAD_REQUESTED = "local_model.download_requested"  # ADR-043
    LOCAL_MODEL_DOWNLOAD_CANCELLED = "local_model.download_cancelled"
    LOCAL_MODEL_DOWNLOAD_FAILED = "local_model.download_failed"
    LOCAL_MODEL_INSTALLED = "local_model.installed"
    LOCAL_MODEL_DELETED = "local_model.deleted"
    LOCAL_MODEL_LOADED = "local_model.loaded"
    LOCAL_MODEL_UNLOADED = "local_model.unloaded"
    LOCAL_MODEL_SETTINGS_UPDATED = "local_model.settings_updated"
    KB_CREATED = "kb.created"
    KB_UPDATED = "kb.updated"
    KB_DELETED = "kb.deleted"
    KB_ACCESS_GRANTED = "kb.access.granted"
    KB_ACCESS_REVOKED = "kb.access.revoked"
    KB_REINDEX_REQUESTED = "kb.reindex.requested"
    # Moving knowledge bases to another embedding profile (ADR-042).
    KB_EMBEDDING_MIGRATION_STARTED = "kb.embedding_migration.started"
    KB_EMBEDDING_MIGRATION_COMPLETED = "kb.embedding_migration.completed"
    KB_EMBEDDING_MIGRATION_FAILED = "kb.embedding_migration.failed"
    KB_EMBEDDING_MIGRATION_CANCELLED = "kb.embedding_migration.cancelled"
    ASSISTANT_CREATED = "assistant.created"
    ASSISTANT_UPDATED = "assistant.updated"
    ASSISTANT_DELETED = "assistant.deleted"
    CONVERSATION_DELETED = "conversation.deleted"
    DOCUMENT_UPLOADED = "document.uploaded"
    DOCUMENT_DELETED = "document.deleted"
    DOCUMENT_REINDEX_REQUESTED = "document.reindex.requested"
    DOCUMENT_FILE_OPENED = "document.file_opened"
    JOB_RETRIED = "job.retried"
    JOB_CANCELLED = "job.cancelled"
    DATA_SOURCE_CREATED = "data_source.created"
    DATA_SOURCE_UPDATED = "data_source.updated"
    DATA_SOURCE_DELETED = "data_source.deleted"
    DATA_SOURCE_OAUTH_STARTED = "data_source.oauth.started"
    DATA_SOURCE_CONNECTED = "data_source.connected"
    DATA_SOURCE_OAUTH_FAILED = "data_source.oauth.failed"
    DATA_SOURCE_DISCONNECTED = "data_source.disconnected"
    SYNC_REQUESTED = "sync.requested"
    NETWORK_EGRESS_DENIED = "network.egress.denied"
    MAINTENANCE_DELETIONS_EXPORTED = "maintenance.deletions_exported"
    MAINTENANCE_DELETION_REAPPLIED = "maintenance.deletion_reapplied"
    MAINTENANCE_AUDIT_PRUNED = "maintenance.audit_pruned"
    MAINTENANCE_USAGE_PRUNED = "maintenance.usage_pruned"
    # AI usage and costs (ADR-031 §8): prices, recalculation; amounts and token counts are never details.
    USAGE_PRICE_CREATED = "usage.price.created"
    USAGE_PRICE_UPDATED = "usage.price.updated"
    USAGE_RECALCULATE_REQUESTED = "usage.recalculate.requested"
    USAGE_EXPORTED = "usage.exported"  # CSV of usage events (ADR-031 §8): the period and row count only
    # Spending limits (ADR-031 §9): the scope, the target ID and the changed fields; amounts are settings.
    USAGE_LIMIT_CREATED = "usage.limit.created"
    USAGE_LIMIT_UPDATED = "usage.limit.updated"
    USAGE_LIMIT_DELETED = "usage.limit.deleted"
    # The migrations of another version ran (ADR-041 §6): details ``from`` (absent the first time) and ``to``.
    SYSTEM_UPGRADED = "system.upgraded"


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Never put secrets, tokens, passwords, plain-text emails or document content into ``details``."""

    action: AuditAction
    outcome: AuditOutcome
    actor_type: ActorType
    actor_user_id: UUID | None = None
    target_type: str | None = None
    target_id: UUID | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    details: dict[str, str | int | bool] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AuditRecord:
    """A stored event as the maintenance tools read it back: identifiers and time only, no details."""

    action: str
    target_type: str | None
    target_id: UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """A stored event as ``GET /audit/events`` returns it (API_CONTRACTS.md §2.16).

    ``details`` were written under the :class:`AuditEntry` rule: no secrets, tokens, passwords, plain-text
    emails or document content.
    """

    id: UUID
    created_at: datetime
    actor_type: str
    actor_user_id: UUID | None
    action: str
    target_type: str | None
    target_id: UUID | None
    outcome: str
    correlation_id: str | None
    ip_address: str | None
    user_agent: str | None
    details: dict[str, object]

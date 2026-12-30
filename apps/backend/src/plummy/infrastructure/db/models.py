"""ORM models for system and identity tables (DATABASE_SCHEMA.md §3, §7.3).

ORM entities never leave the infrastructure layer: repositories map them to domain dataclasses.
Every change here needs an Alembic revision; a test compares the models with the migrated schema.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from plummy.infrastructure.db.base import Base
from plummy.infrastructure.db.types import Vector

NOW = text("now()")


def _ts(*, nullable: bool = True, default_now: bool = False) -> Mapped[Any]:
    return mapped_column(
        DateTime(timezone=True), nullable=nullable, server_default=NOW if default_now else None
    )


class UserModel(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'disabled', 'invited')", name="status"),
        CheckConstraint("char_length(display_name) BETWEEN 1 AND 200", name="display_name_length"),
        CheckConstraint("locale ~ '^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$'", name="locale"),
        Index("ix_users_status", "status"),
        # A soft-deleted user frees its email (ADR-015 / DATABASE_SCHEMA.md §3.2).
        Index("uq_users_email_active", "email", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_users_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    display_name: Mapped[str] = mapped_column(Text(), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text(), nullable=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'active'"))
    locale: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_login_at: Mapped[datetime | None] = _ts()
    password_changed_at: Mapped[datetime | None] = _ts()
    deleted_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class InstanceStateModel(Base):
    __tablename__ = "instance_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        CheckConstraint(
            "initialized_at IS NULL OR initialized_by_user_id IS NOT NULL", name="initialized_by"
        ),
        CheckConstraint(
            "bootstrap_token_hash IS NULL OR octet_length(bootstrap_token_hash) = 32",
            name="bootstrap_token_hash_length",
        ),
        CheckConstraint(
            "setup_code_hash IS NULL OR octet_length(setup_code_hash) = 32", name="setup_code_hash_length"
        ),
        CheckConstraint(
            "setup_code_delivery IS NULL OR setup_code_delivery IN ('pending', 'sent', 'failed')",
            name="setup_code_delivery",
        ),
        CheckConstraint("setup_code_attempts >= 0", name="setup_code_attempts"),
        CheckConstraint(
            "setup_admin_locale ~ '^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$'", name="setup_admin_locale"
        ),
        CheckConstraint(
            r"installed_version ~ '^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(-dev\.[0-9]{1,9})?$'",
            name="installed_version",
        ),
    )

    id: Mapped[int] = mapped_column(SmallInteger(), primary_key=True, autoincrement=False)
    initialized_at: Mapped[datetime | None] = _ts()
    initialized_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    bootstrap_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary(), nullable=True)
    bootstrap_token_expires_at: Mapped[datetime | None] = _ts()
    bootstrap_token_used_at: Mapped[datetime | None] = _ts()
    # The setup wizard (ADR-028 §3): the administrator waiting for the email code and the code (hashes only).
    setup_admin_email: Mapped[str | None] = mapped_column(CITEXT(), nullable=True)
    setup_admin_display_name: Mapped[str | None] = mapped_column(Text(), nullable=True)
    setup_admin_password_hash: Mapped[str | None] = mapped_column(Text(), nullable=True)
    setup_admin_locale: Mapped[str | None] = mapped_column(Text(), nullable=True)
    setup_code_hash: Mapped[bytes | None] = mapped_column(LargeBinary(), nullable=True)
    setup_code_expires_at: Mapped[datetime | None] = _ts()
    setup_code_attempts: Mapped[int] = mapped_column(SmallInteger(), nullable=False, server_default=text("0"))
    setup_code_requested_at: Mapped[datetime | None] = _ts()
    setup_code_delivery: Mapped[str | None] = mapped_column(Text(), nullable=True)
    setup_mail_verified_at: Mapped[datetime | None] = _ts()
    # The version whose migrations ran last (ADR-041 §6), written by ``migrate``.
    installed_version: Mapped[str | None] = mapped_column(Text(), nullable=True)
    installed_at: Mapped[datetime | None] = _ts()
    # The embedding profile new knowledge bases get when none is named (ADR-043 §6).
    default_embedding_config_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "embedding_provider_configs.id",
            name="fk_instance_state_default_embedding_config_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class MailSettingsModel(Base):
    """The relay of outgoing mail typed in the wizard or the administration page (ADR-028 §1)."""

    __tablename__ = "mail_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        CheckConstraint("port BETWEEN 1 AND 65535", name="port"),
        CheckConstraint("security IN ('starttls', 'tls')", name="security"),
        CheckConstraint("(username IS NULL) = (password_secret_id IS NULL)", name="credentials"),
    )

    id: Mapped[int] = mapped_column(SmallInteger(), primary_key=True, autoincrement=False)
    host: Mapped[str] = mapped_column(Text(), nullable=False)
    port: Mapped[int] = mapped_column(Integer(), nullable=False)
    security: Mapped[str] = mapped_column(Text(), nullable=False)
    sender: Mapped[str] = mapped_column(Text(), nullable=False)
    username: Mapped[str | None] = mapped_column(Text(), nullable=True)
    password_secret_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("secret_references.id", ondelete="RESTRICT"), nullable=True
    )
    provider: Mapped[str | None] = mapped_column(Text(), nullable=True)
    verified_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ConnectorSettingsModel(Base):
    """The OAuth client of one connector typed on the settings page (ADR-034 §1)."""

    __tablename__ = "connector_settings"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('google_drive', 'microsoft_365', 'yandex_disk')", name="source_type"
        ),
        CheckConstraint("(source_type = 'microsoft_365') = (tenant_id IS NOT NULL)", name="tenant"),
        CheckConstraint("char_length(client_id) BETWEEN 1 AND 256", name="client_id_length"),
        UniqueConstraint("client_secret_id"),
    )

    source_type: Mapped[str] = mapped_column(Text(), primary_key=True)
    client_id: Mapped[str] = mapped_column(Text(), nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    client_secret_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("secret_references.id", ondelete="RESTRICT"), nullable=False
    )
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ApplicationSettingsModel(Base):
    """Application Settings (ADR-006 §2): one typed, versioned ``jsonb`` document."""

    __tablename__ = "application_settings"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(SmallInteger(), primary_key=True, autoincrement=False)
    settings_version: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("1"))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, server_default=text("'{}'::jsonb"))
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PermissionModel(Base):
    __tablename__ = "permissions"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    key: Mapped[str] = mapped_column(Text(), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text(), nullable=False)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class RoleModel(Base):
    __tablename__ = "roles"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    key: Mapped[str] = mapped_column(Text(), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text(), nullable=False)
    description: Mapped[str] = mapped_column(Text(), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class RolePermissionModel(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (Index("ix_role_permissions_permission_id", "permission_id"),)

    role_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class UserRoleModel(Base):
    __tablename__ = "user_roles"
    __table_args__ = (Index("ix_user_roles_role_id", "role_id"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), primary_key=True
    )
    granted_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class GroupModel(Base):
    __tablename__ = "groups"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("description IS NULL OR char_length(description) <= 500", name="description_length"),
        Index("uq_groups_name_active", "name", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_groups_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class UserGroupModel(Base):
    __tablename__ = "user_groups"
    __table_args__ = (Index("ix_user_groups_group_id", "group_id"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class GroupRoleModel(Base):
    __tablename__ = "group_roles"
    __table_args__ = (Index("ix_group_roles_role_id", "role_id"),)

    group_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), primary_key=True
    )
    granted_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class ActivationTokenModel(Base):
    __tablename__ = "user_activation_tokens"
    __table_args__ = (CheckConstraint("octet_length(token_hash) = 32", name="token_hash_length"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, unique=True)
    expires_at: Mapped[datetime] = _ts(nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class PasswordResetTokenModel(Base):
    """The only password reset link of a user (ADR-027 §2): its SHA-256, never the token."""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_length"),
        CheckConstraint("expires_at > created_at", name="expiry"),
        Index("ix_password_reset_tokens_expires_at", "expires_at"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, unique=True)
    created_at: Mapped[datetime] = _ts(nullable=False)
    expires_at: Mapped[datetime] = _ts(nullable=False)


class SessionModel(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(
            "revoke_reason IN ('logout', 'superseded', 'admin', 'password_change', 'user_disabled', "
            "'identity_unlinked', 'password_reset')",
            name="revoke_reason",
        ),
        CheckConstraint("auth_method IN ('password', 'oidc')", name="auth_method"),
        CheckConstraint("(revoked_at IS NULL) = (revoke_reason IS NULL)", name="revoked_consistency"),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_length"),
        CheckConstraint("char_length(user_agent) <= 512", name="user_agent_length"),
        Index("ix_sessions_user_id_active", "user_id", postgresql_where=text("revoked_at IS NULL")),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, unique=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    last_seen_at: Mapped[datetime] = _ts(nullable=False)
    expires_at: Mapped[datetime] = _ts(nullable=False)
    revoked_at: Mapped[datetime | None] = _ts()
    revoke_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text(), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(INET(), nullable=True)
    auth_method: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'password'"))


class UserIdentityModel(Base):
    """A user's identity at the OpenID Connect provider (ADR-026 §4): matched by (issuer, subject) only."""

    __tablename__ = "user_identities"
    __table_args__ = (
        CheckConstraint("char_length(issuer) BETWEEN 1 AND 2048", name="issuer_length"),
        CheckConstraint("char_length(subject) BETWEEN 1 AND 255", name="subject_length"),
        CheckConstraint("email IS NULL OR char_length(email) <= 320", name="email_length"),
        UniqueConstraint("issuer", "subject"),
        UniqueConstraint("user_id", "issuer"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    issuer: Mapped[str] = mapped_column(Text(), nullable=False)
    subject: Mapped[str] = mapped_column(Text(), nullable=False)
    email: Mapped[str | None] = mapped_column(CITEXT(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    last_login_at: Mapped[datetime | None] = _ts()


class AuditLogModel(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint("actor_type IN ('user', 'anonymous', 'system', 'worker')", name="actor_type"),
        CheckConstraint("outcome IN ('success', 'denied', 'failure')", name="outcome"),
        Index("ix_audit_logs_created_at", text("created_at DESC")),
        Index("ix_audit_logs_action_created_at", "action", "created_at"),
        Index("ix_audit_logs_target", "target_type", "target_id"),
        Index("ix_audit_logs_actor_user_id_created_at", "actor_user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    actor_type: Mapped[str] = mapped_column(Text(), nullable=False)
    # No foreign key: audit records outlive the users they mention.
    actor_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(Text(), nullable=False)
    target_type: Mapped[str | None] = mapped_column(Text(), nullable=True)
    target_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    outcome: Mapped[str] = mapped_column(Text(), nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(INET(), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text(), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )


class SecretReferenceModel(Base):
    """Encrypted secrets (ADR-016). Only ciphertext: the key ring lives outside the database."""

    __tablename__ = "secret_references"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('ai_api_key', 'oauth_refresh_token', 'oauth_client_secret', 'smtp_password',"
            " 'billing_admin_key')",
            name="kind",
        ),
        CheckConstraint("backend = 'db_encrypted'", name="backend"),
        CheckConstraint("algorithm = 'AES-256-GCM'", name="algorithm"),
        CheckConstraint("octet_length(nonce) = 12", name="nonce_length"),
        # GCM tag (16 bytes) plus at least one byte of plaintext.
        CheckConstraint("octet_length(ciphertext) > 16", name="ciphertext_length"),
        CheckConstraint("key_id ~ '^[A-Za-z0-9._-]{1,32}$'", name="key_id_format"),
        CheckConstraint("hint IS NULL OR char_length(hint) = 4", name="hint_length"),
        Index("ix_secret_references_key_id", "key_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text(), nullable=False)
    backend: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'db_encrypted'"))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    key_id: Mapped[str] = mapped_column(Text(), nullable=False)
    algorithm: Mapped[str] = mapped_column(Text(), nullable=False)
    hint: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    rotated_at: Mapped[datetime | None] = _ts()


class AIProviderModel(Base):
    """AI providers (DATABASE_SCHEMA.md §4.2). The API key is only referenced (``secret_references``)."""

    __tablename__ = "ai_providers"
    __table_args__ = (
        CheckConstraint(
            "provider_type IN ('openai', 'anthropic', 'ollama', 'openai_compatible', 'local_bge_m3')",
            name="provider_type",
        ),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("char_length(base_url) BETWEEN 1 AND 2048", name="base_url_length"),
        CheckConstraint(
            "last_test_status IS NULL OR last_test_status IN ('ok', 'failed')", name="last_test_status"
        ),
        # Only a typed error code is stored, never provider output.
        CheckConstraint(
            "last_test_error IS NULL OR last_test_error ~ '^[a-z_]{1,64}$'", name="last_test_error_code"
        ),
        CheckConstraint("jsonb_typeof(settings) = 'object'", name="settings_object"),
        Index(
            "uq_ai_providers_name_active", "name", unique=True, postgresql_where=text("deleted_at IS NULL")
        ),
        Index("ix_ai_providers_created_at_id", "created_at", "id"),
        Index("uq_ai_providers_secret_ref_id", "secret_ref_id", unique=True),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    provider_type: Mapped[str] = mapped_column(Text(), nullable=False)
    base_url: Mapped[str] = mapped_column(Text(), nullable=False)
    secret_ref_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("secret_references.id", ondelete="SET NULL"), nullable=True
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("true"))
    last_test_at: Mapped[datetime | None] = _ts()
    last_test_status: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_test_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class ModelConfigModel(Base):
    """Chat models of a provider (DATABASE_SCHEMA.md §4.3)."""

    __tablename__ = "model_configs"
    __table_args__ = (
        CheckConstraint("kind = 'chat'", name="kind"),
        CheckConstraint("char_length(model_id) BETWEEN 1 AND 256", name="model_id_length"),
        CheckConstraint(
            "display_name IS NULL OR char_length(display_name) <= 200", name="display_name_length"
        ),
        CheckConstraint("context_window IS NULL OR context_window > 0", name="context_window"),
        CheckConstraint("max_output_tokens IS NULL OR max_output_tokens > 0", name="max_output_tokens"),
        UniqueConstraint("provider_id", "model_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    provider_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ai_providers.id", ondelete="CASCADE"), nullable=False
    )
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text(), nullable=True)
    kind: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'chat'"))
    context_window: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    default_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class EmbeddingProfileModel(Base):
    """Embedding profiles (DATABASE_SCHEMA.md §4.4). Immutable except ``name`` and ``status``."""

    __tablename__ = "embedding_provider_configs"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),
        CheckConstraint("char_length(model_id) BETWEEN 1 AND 256", name="model_id_length"),
        CheckConstraint("dimensions BETWEEN 1 AND 16000", name="dimensions"),
        CheckConstraint("distance_metric IN ('cosine', 'inner_product', 'l2')", name="distance_metric"),
        CheckConstraint("max_input_tokens IS NULL OR max_input_tokens > 0", name="max_input_tokens"),
        CheckConstraint("status IN ('active', 'deprecated', 'retired')", name="status"),
        UniqueConstraint("name"),
        Index("ix_embedding_provider_configs_provider_id", "provider_id"),
        Index("ix_embedding_provider_configs_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    provider_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ai_providers.id", ondelete="RESTRICT"), nullable=False
    )
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer(), nullable=False)
    distance_metric: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'cosine'"))
    normalize: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("false"))
    max_input_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


# --- knowledge (DATABASE_SCHEMA.md §5) ---------------------------------------------------------------------

_KEY_CHECK = "~ '^[0-9a-f]{32}$'"  # server-generated storage keys (application/storage.py)
_ERROR_CODE_CHECK = "~ '^[a-z_]{1,64}$'"  # typed codes only, never document content or provider output
# Full-text search configuration of chunks (ADR-018); retrieval parses queries with the same configuration.
FTS_CONFIG = "russian"
SEARCH_VECTOR_EXPRESSION = f"to_tsvector('{FTS_CONFIG}'::regconfig, content)"


class KnowledgeBaseModel(Base):
    """Knowledge bases (DATABASE_SCHEMA.md §5.1). Soft-deleted; the name is unique among live ones."""

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint("description IS NULL OR char_length(description) <= 2000", name="description_length"),
        CheckConstraint("jsonb_typeof(chunking_settings) = 'object'", name="chunking_settings_object"),
        Index(
            "uq_knowledge_bases_name_active", "name", unique=True, postgresql_where=text("deleted_at IS NULL")
        ),
        Index("ix_knowledge_bases_created_at_id", "created_at", "id"),
        Index("ix_knowledge_bases_embedding_config_id", "embedding_config_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    embedding_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_provider_configs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    chunking_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class KnowledgeBaseAccessModel(Base):
    """KB-level grants to a user or a group (DATABASE_SCHEMA.md §5.2)."""

    __tablename__ = "knowledge_base_access"
    __table_args__ = (
        CheckConstraint("principal_type IN ('user', 'group')", name="principal_type"),
        CheckConstraint("access_level IN ('read', 'manage')", name="access_level"),
        CheckConstraint(
            "(principal_type = 'user') = (user_id IS NOT NULL) "
            "AND (principal_type = 'group') = (group_id IS NOT NULL)",
            name="principal",
        ),
        UniqueConstraint("knowledge_base_id", "user_id"),
        UniqueConstraint("knowledge_base_id", "group_id"),
        Index("ix_knowledge_base_access_user_id", "user_id"),
        Index("ix_knowledge_base_access_group_id", "group_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    knowledge_base_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    principal_type: Mapped[str] = mapped_column(Text(), nullable=False)
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    group_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=True
    )
    access_level: Mapped[str] = mapped_column(Text(), nullable=False)
    granted_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class DataSourceModel(Base):
    """Document sources (DATABASE_SCHEMA.md §5.4, ADR-008). Sync columns arrive with the connectors."""

    __tablename__ = "data_sources"
    __table_args__ = (
        CheckConstraint("type IN ('upload', 'google_drive', 'microsoft_365', 'yandex_disk')", name="type"),
        CheckConstraint("status IN ('active', 'paused', 'error', 'disconnected')", name="status"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint("jsonb_typeof(config) = 'object'", name="config_object"),
        CheckConstraint("(type = 'upload') = (owner_knowledge_base_id IS NOT NULL)", name="upload_owner"),
        CheckConstraint(
            "sync_interval_minutes IS NULL OR sync_interval_minutes BETWEEN 5 AND 1440", name="sync_interval"
        ),
        CheckConstraint(
            "last_sync_status IS NULL OR last_sync_status IN ('succeeded', 'failed', 'cancelled')",
            name="last_sync_status",
        ),
        CheckConstraint("sync_cursor IS NULL OR char_length(sync_cursor) <= 2048", name="cursor_length"),
        CheckConstraint(f"last_error IS NULL OR last_error {_ERROR_CODE_CHECK}", name="last_error_format"),
        UniqueConstraint("owner_knowledge_base_id"),
        Index(
            "ix_data_sources_next_sync_at",
            "next_sync_at",
            postgresql_where=text("status = 'active' AND deleted_at IS NULL AND next_sync_at IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text(), nullable=False)
    owner_knowledge_base_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("knowledge_bases.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'active'"))
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    # Sync state of external sources (ADR-020 §8); the cursor moves only after a processed page.
    sync_cursor: Mapped[str | None] = mapped_column(Text(), nullable=True)
    sync_interval_minutes: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    next_sync_at: Mapped[datetime | None] = _ts()
    last_sync_at: Mapped[datetime | None] = _ts()
    last_reconciled_at: Mapped[datetime | None] = _ts()
    last_sync_status: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class DataSourceCredentialModel(Base):
    """OAuth credentials of an external source (DATABASE_SCHEMA.md §5.5, ADR-020 §7): a reference to the
    encrypted refresh token only; the access token is never stored."""

    __tablename__ = "data_source_credentials"
    __table_args__ = (
        CheckConstraint("status IN ('valid', 'expired', 'revoked')", name="status"),
        CheckConstraint(
            "account_label IS NULL OR char_length(account_label) <= 320", name="account_label_length"
        ),
        CheckConstraint("(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_consistent"),
        UniqueConstraint("secret_ref_id"),
    )

    data_source_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True
    )
    secret_ref_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("secret_references.id", ondelete="RESTRICT"), nullable=False
    )
    account_label: Mapped[str | None] = mapped_column(Text(), nullable=True)
    granted_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text()), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    last_refreshed_at: Mapped[datetime | None] = _ts()
    revoked_at: Mapped[datetime | None] = _ts()
    connected_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SyncJobModel(Base):
    """Sync runs of an external source (DATABASE_SCHEMA.md §7.2, ADR-020 §8); one active per source."""

    __tablename__ = "sync_jobs"
    __table_args__ = (
        CheckConstraint("trigger IN ('manual', 'schedule', 'reconciliation', 'initial')", name="trigger"),
        CheckConstraint("mode IN ('initial', 'incremental', 'reconciliation')", name="mode"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead')", name="status"
        ),
        CheckConstraint("jsonb_typeof(stats) = 'object'", name="stats_object"),
        CheckConstraint("attempt >= 0 AND max_attempts BETWEEN 1 AND 20", name="attempts"),
        CheckConstraint(f"error_code IS NULL OR error_code {_ERROR_CODE_CHECK}", name="error_code_format"),
        CheckConstraint(
            "error_message IS NULL OR char_length(error_message) <= 500", name="error_message_length"
        ),
        Index(
            "sync_jobs_one_active_per_source",
            "data_source_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index(
            "ix_sync_jobs_data_source_id_queued_at", "data_source_id", text("queued_at DESC"), text("id DESC")
        ),
        Index(
            "ix_sync_jobs_status_updated_at",
            "status",
            "updated_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    data_source_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )
    trigger: Mapped[str] = mapped_column(Text(), nullable=False)
    mode: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    cursor_before: Mapped[str | None] = mapped_column(Text(), nullable=True)
    cursor_after: Mapped[str | None] = mapped_column(Text(), nullable=True)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False, server_default=text("'{}'::jsonb"))
    attempt: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("5"))
    celery_task_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    requested_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    queued_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    started_at: Mapped[datetime | None] = _ts()
    finished_at: Mapped[datetime | None] = _ts()
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class KnowledgeBaseSourceModel(Base):
    """Sources attached to a knowledge base (DATABASE_SCHEMA.md §5.6)."""

    __tablename__ = "knowledge_base_sources"
    # A source belongs to one knowledge base (ADR-020 §6).
    __table_args__ = (UniqueConstraint("data_source_id"),)

    knowledge_base_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), primary_key=True
    )
    data_source_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class AssistantModel(Base):
    """Assistants (DATABASE_SCHEMA.md §5.3, ADR-005). Soft-deleted; the name is unique among live ones."""

    __tablename__ = "assistants"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint("description IS NULL OR char_length(description) <= 2000", name="description_length"),
        CheckConstraint("char_length(instructions) <= 20000", name="instructions_length"),
        CheckConstraint("jsonb_typeof(retrieval_settings) = 'object'", name="retrieval_settings_object"),
        CheckConstraint("max_context_tokens BETWEEN 256 AND 128000", name="max_context_tokens"),
        CheckConstraint("max_history_messages BETWEEN 0 AND 100", name="max_history_messages"),
        CheckConstraint("max_output_tokens BETWEEN 1 AND 128000", name="max_output_tokens"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        CheckConstraint("model_config_id IS NOT NULL OR deleted_at IS NOT NULL", name="model_config"),
        Index("uq_assistants_name_active", "name", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_assistants_created_at_id", "created_at", "id"),
        Index("ix_assistants_model_config_id", "model_config_id"),
        Index("ix_assistants_embedding_config_id", "embedding_config_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    instructions: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("''"))
    model_config_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True
    )
    embedding_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_provider_configs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    retrieval_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    max_context_tokens: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("8000"))
    max_history_messages: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("10"))
    max_output_tokens: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("1024"))
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'active'"))
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class AssistantKnowledgeBaseModel(Base):
    """Knowledge bases of an assistant (DATABASE_SCHEMA.md §5.3)."""

    __tablename__ = "assistant_knowledge_bases"
    __table_args__ = (Index("ix_assistant_knowledge_bases_knowledge_base_id", "knowledge_base_id"),)

    assistant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assistants.id", ondelete="CASCADE"), primary_key=True
    )
    knowledge_base_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class AssistantChatModelModel(Base):
    """Extra chat models an assistant allows besides its main one (ADR-038)."""

    __tablename__ = "assistant_models"
    __table_args__ = (Index("ix_assistant_models_model_config_id", "model_config_id"),)

    assistant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assistants.id", ondelete="CASCADE"), primary_key=True
    )
    model_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("model_configs.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class DocumentModel(Base):
    """Documents (DATABASE_SCHEMA.md §5.7). ``filename`` is for display only, never a storage path."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("char_length(external_id) BETWEEN 1 AND 512", name="external_id_length"),
        CheckConstraint("char_length(filename) BETWEEN 1 AND 255", name="filename_length"),
        CheckConstraint(
            "processing_status IN ('pending', 'processing', 'indexed', 'failed', 'skipped')",
            name="processing_status",
        ),
        CheckConstraint(
            "deletion_reason IS NULL OR deletion_reason IN "
            "('user', 'remote_deleted', 'out_of_scope', 'source_deleted', 'kb_deleted')",
            name="deletion_reason",
        ),
        CheckConstraint("(deleted_at IS NULL) = (deletion_reason IS NULL)", name="deletion_consistent"),
        CheckConstraint("jsonb_typeof(source_metadata) = 'object'", name="source_metadata_object"),
        # Unique among live documents: a restored file gets a new document beside the deleted one (0016).
        Index(
            "uq_documents_live_external_id",
            "data_source_id",
            "external_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_documents_data_source_id_created_at_id", "data_source_id", "created_at", "id"),
        Index("ix_documents_processing_status", "processing_status"),
        Index("ix_documents_deleted_at", "deleted_at"),
        Index("ix_documents_updated_at", "updated_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    data_source_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(Text(), nullable=False)
    filename: Mapped[str] = mapped_column(Text(), nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text(), nullable=True)
    external_path: Mapped[str | None] = mapped_column(Text(), nullable=True)
    external_etag: Mapped[str | None] = mapped_column(Text(), nullable=True)
    current_version_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "document_versions.id",
            ondelete="SET NULL",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        nullable=True,
    )
    processing_status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'pending'"))
    source_created_at: Mapped[datetime | None] = _ts()
    source_modified_at: Mapped[datetime | None] = _ts()
    source_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()
    deletion_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    purged_at: Mapped[datetime | None] = _ts()


class DocumentVersionModel(Base):
    """Immutable document versions (DATABASE_SCHEMA.md §5.8): content never changes, only processing state."""

    __tablename__ = "document_versions"
    __table_args__ = (
        CheckConstraint("version_number > 0", name="version_number"),
        CheckConstraint("octet_length(checksum_sha256) = 32", name="checksum_length"),
        CheckConstraint("size_bytes >= 0", name="size_bytes"),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="page_count"),
        CheckConstraint(f"storage_key {_KEY_CHECK}", name="storage_key_format"),
        CheckConstraint(
            f"extracted_storage_key IS NULL OR extracted_storage_key {_KEY_CHECK}",
            name="extracted_storage_key_format",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'ready', 'failed', 'outdated', 'deleted')", name="status"
        ),
        CheckConstraint(f"error_code IS NULL OR error_code {_ERROR_CODE_CHECK}", name="error_code_format"),
        CheckConstraint(
            "error_message IS NULL OR char_length(error_message) <= 500", name="error_message_length"
        ),
        CheckConstraint("active_chunk_set IS NULL OR active_chunk_set > 0", name="active_chunk_set"),
        CheckConstraint("extraction_revision IS NULL OR extraction_revision > 0", name="extraction_revision"),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_object"),
        UniqueConstraint("document_id", "version_number"),
        UniqueConstraint("document_id", "checksum_sha256"),
        Index("ix_document_versions_status", "status"),
        Index("ix_document_versions_document_id_status", "document_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    checksum_sha256: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    mime_type: Mapped[str] = mapped_column(Text(), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    storage_key: Mapped[str] = mapped_column(Text(), nullable=False)
    extracted_storage_key: Mapped[str | None] = mapped_column(Text(), nullable=True)
    external_version: Mapped[str | None] = mapped_column(Text(), nullable=True)
    parser: Mapped[str | None] = mapped_column(Text(), nullable=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'pending'"))
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    active_chunk_set: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    extraction_revision: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    processed_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class DocumentChunkModel(Base):
    """Chunks of a version (DATABASE_SCHEMA.md §5.9); PostgreSQL computes ``search_vector`` (ADR-018)."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint("chunk_set > 0", name="chunk_set"),
        CheckConstraint("chunk_index >= 0", name="chunk_index"),
        CheckConstraint("octet_length(content_hash) = 32", name="content_hash_length"),
        CheckConstraint("token_count >= 0", name="token_count"),
        CheckConstraint(
            "page_start IS NULL OR page_end IS NULL OR page_start <= page_end", name="page_range"
        ),
        CheckConstraint("row_start IS NULL OR row_end IS NULL OR row_start <= row_end", name="row_range"),
        UniqueConstraint("document_version_id", "chunk_set", "chunk_index"),
        Index("ix_document_chunks_data_source_id", "data_source_id"),
        Index("ix_document_chunks_document_id", "document_id"),
        Index("ix_document_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    document_version_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False
    )
    data_source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_set: Mapped[int] = mapped_column(Integer(), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer(), nullable=False)
    content: Mapped[str] = mapped_column(Text(), nullable=False)
    content_hash: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    token_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    page_start: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    section_path: Mapped[list[str] | None] = mapped_column(ARRAY(Text()), nullable=True)
    sheet_name: Mapped[str | None] = mapped_column(Text(), nullable=True)
    row_start: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    row_end: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    # Never written by the application: the database derives it from ``content`` (ADR-018).
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR(), Computed(SEARCH_VECTOR_EXPRESSION, persisted=True), nullable=False
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class EmbeddingModel(Base):
    """Vectors of chunks per embedding profile (ADR-017 §1); per-profile HNSW indexes are made at runtime."""

    __tablename__ = "embeddings"
    __table_args__ = (
        CheckConstraint("dimensions BETWEEN 1 AND 4000", name="dimensions"),
        CheckConstraint("vector_dims(embedding) = dimensions", name="embedding_dimensions"),
        UniqueConstraint("chunk_id", "embedding_config_id"),
        Index("ix_embeddings_config_version", "embedding_config_id", "document_version_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("document_chunks.id", ondelete="CASCADE"), nullable=False
    )
    embedding_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_provider_configs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer(), nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class LocalModelModel(Base):
    """Installation and settings of the local embedding model (DATABASE_SCHEMA.md §4.5, ADR-043). Whether it
    is in memory is known to the inference service only."""

    __tablename__ = "local_models"
    __table_args__ = (
        CheckConstraint("key ~ '^[a-z0-9-]{1,64}$'", name="key_format"),
        CheckConstraint(
            "status IN ('not_downloaded', 'downloading', 'verifying', 'installed', 'deleting', 'error')",
            name="status",
        ),
        CheckConstraint("stage IS NULL OR stage IN ('download', 'checksum', 'trial')", name="stage"),
        CheckConstraint(
            "(status IN ('downloading', 'verifying', 'deleting')) = (operation_id IS NOT NULL)",
            name="operation",
        ),
        CheckConstraint("(status = 'installed') = (installed_at IS NOT NULL)", name="installed_at"),
        CheckConstraint("(status = 'error') = (error_code IS NOT NULL)", name="error"),
        CheckConstraint(f"error_code IS NULL OR error_code {_ERROR_CODE_CHECK}", name="error_code_format"),
        CheckConstraint("downloaded_bytes >= 0", name="downloaded_bytes"),
        CheckConstraint("batch_size BETWEEN 1 AND 64", name="batch_size"),
        CheckConstraint("max_tokens BETWEEN 512 AND 8192", name="max_tokens"),
        CheckConstraint(
            "auto_unload_seconds = 0 OR auto_unload_seconds BETWEEN 30 AND 604800", name="auto_unload_seconds"
        ),
    )

    key: Mapped[str] = mapped_column(Text(), primary_key=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'not_downloaded'"))
    stage: Mapped[str | None] = mapped_column(Text(), nullable=True)
    revision: Mapped[str | None] = mapped_column(Text(), nullable=True)
    downloaded_bytes: Mapped[int] = mapped_column(BigInteger(), nullable=False, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    operation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    lease_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = _ts()
    requested_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    installed_at: Mapped[datetime | None] = _ts()
    batch_size: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("8"))
    max_tokens: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("1024"))
    auto_unload_seconds: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("600"))
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class EmbeddingMigrationModel(Base):
    """Moves of knowledge bases to another embedding profile (DATABASE_SCHEMA.md §5.12, ADR-042)."""

    __tablename__ = "embedding_migrations"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed', 'cancelled')", name="status"),
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_at"),
        CheckConstraint(f"error_code IS NULL OR error_code {_ERROR_CODE_CHECK}", name="error_code_format"),
        Index("ix_embedding_migrations_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    target_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "embedding_provider_configs.id",
            name="fk_embedding_migrations_target_config_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'running'"))
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    requested_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    finished_at: Mapped[datetime | None] = _ts()


class EmbeddingMigrationItemModel(Base):
    """Knowledge bases of a migration; ``active`` while it runs: one running migration per knowledge base."""

    __tablename__ = "embedding_migration_items"
    __table_args__ = (
        Index(
            "uq_embedding_migration_items_active",
            "knowledge_base_id",
            unique=True,
            postgresql_where=text("active"),
        ),
    )

    migration_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("embedding_migrations.id", ondelete="CASCADE"), primary_key=True
    )
    knowledge_base_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), primary_key=True
    )
    previous_config_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "embedding_provider_configs.id",
            name="fk_embedding_migration_items_previous_config_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    active: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("true"))


class IngestionJobModel(Base):
    """Ingestion attempts (DATABASE_SCHEMA.md §7.1); ``idempotency_key`` makes repeats a no-op (SC-09)."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        CheckConstraint("kind IN ('ingest', 'reindex', 'delete', 'purge', 'embed')", name="kind"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead')", name="status"
        ),
        CheckConstraint(
            "stage IN ('fetch', 'authorize', 'validate_type', 'security_check', 'store_original', 'parse', "
            "'normalize', 'chunk', 'embed', 'persist', 'finalize', 'report')",
            name="stage",
        ),
        CheckConstraint(
            "result IS NULL OR result IN ('processed', 'skipped_already_processed', 'skipped_unchanged')",
            name="result",
        ),
        CheckConstraint("attempt >= 0 AND max_attempts >= 1", name="attempts"),
        CheckConstraint(f"error_code IS NULL OR error_code {_ERROR_CODE_CHECK}", name="error_code_format"),
        CheckConstraint(
            "error_message IS NULL OR char_length(error_message) <= 500", name="error_message_length"
        ),
        CheckConstraint("char_length(idempotency_key) BETWEEN 1 AND 200", name="idempotency_key_length"),
        CheckConstraint("jsonb_typeof(progress) = 'object'", name="progress_object"),
        UniqueConstraint("idempotency_key"),
        Index("ix_ingestion_jobs_status", "status"),
        Index("ix_ingestion_jobs_document_id", "document_id"),
        Index("ix_ingestion_jobs_queued_at_id", "queued_at", "id"),
        Index(
            "ix_ingestion_jobs_unpublished",
            "updated_at",
            postgresql_where=text("status = 'queued' AND celery_task_id IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    document_version_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'queued'"))
    stage: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'fetch'"))
    idempotency_key: Mapped[str] = mapped_column(Text(), nullable=False)
    result: Mapped[str | None] = mapped_column(Text(), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("5"))
    celery_task_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    progress: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    requested_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    queued_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    started_at: Mapped[datetime | None] = _ts()
    finished_at: Mapped[datetime | None] = _ts()
    # Last change of the row (set by the repository): the beat sweep finds queued jobs left unpublished.
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class ConversationModel(Base):
    """A user's conversation with an assistant (DATABASE_SCHEMA.md §6.1); private to its owner."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="title_length"),
        CheckConstraint("title_source IN ('auto', 'generated', 'user')", name="title_source"),
        Index(
            "ix_conversations_user_id_last_message_at",
            "user_id",
            text("last_message_at DESC"),
            text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_conversations_assistant_id", "assistant_id"),
        Index("ix_conversations_model_config_id", "model_config_id"),
        Index("ix_conversations_deleted_at", "deleted_at", postgresql_where=text("deleted_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assistant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assistants.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text(), nullable=False)
    title_source: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'auto'"))
    # The model chosen in the conversation (ADR-038); NULL: the assistant's main model.
    model_config_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    last_message_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    deleted_at: Mapped[datetime | None] = _ts()


class MessageModel(Base):
    """A message of a conversation (DATABASE_SCHEMA.md §6.2); ``client_message_id`` dedupes sending."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("sequence >= 1", name="sequence"),
        CheckConstraint("role IN ('user', 'assistant')", name="role"),
        CheckConstraint("status IN ('completed', 'streaming', 'stopped', 'failed')", name="status"),
        CheckConstraint("char_length(content) <= 200000", name="content_length"),
        CheckConstraint("(role = 'user') = (client_message_id IS NOT NULL)", name="client_message_id"),
        UniqueConstraint("conversation_id", "sequence"),
        UniqueConstraint("conversation_id", "client_message_id"),
        Index("ix_messages_streaming", "created_at", postgresql_where=text("status = 'streaming'")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer(), nullable=False)
    role: Mapped[str] = mapped_column(Text(), nullable=False)
    content: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    client_message_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    completed_at: Mapped[datetime | None] = _ts()


class MessageCitationModel(Base):
    """A validated citation of an answer, as a snapshot (DATABASE_SCHEMA.md §6.3). No foreign keys to the
    document: history stays readable after a purge, and opening a citation checks access again."""

    __tablename__ = "message_citations"
    __table_args__ = (
        CheckConstraint("citation_key ~ '^c[0-9]{1,4}$'", name="citation_key"),
        CheckConstraint("ordinal >= 1", name="ordinal"),
        UniqueConstraint("message_id", "ordinal"),
    )

    message_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    citation_key: Mapped[str] = mapped_column(Text(), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer(), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(Text(), nullable=False)
    page: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    section: Mapped[str | None] = mapped_column(Text(), nullable=True)
    sheet: Mapped[str | None] = mapped_column(Text(), nullable=True)
    row_index: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    snippet: Mapped[str] = mapped_column(Text(), nullable=False)
    viewer_route: Mapped[str] = mapped_column(Text(), nullable=False)
    # Addresses found verbatim in the cited chunk: the only clickable links of the answer (audit SEC-05).
    links: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), nullable=False, server_default=text("'{}'::text[]")
    )


class GenerationRunModel(Base):
    """One answer generation: configuration used, outcome and metrics (DATABASE_SCHEMA.md §6.4, ADR-019).
    No prompt and no retrieved text: only the chunk IDs."""

    __tablename__ = "generation_runs"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'stopped', 'failed')", name="status"),
        CheckConstraint(
            "finish_reason IS NULL OR finish_reason IN ('stop', 'length', 'user_cancelled', 'error')",
            name="finish_reason",
        ),
        CheckConstraint("rejected_citation_count >= 0", name="counters"),
        UniqueConstraint("message_id"),
        Index("ix_generation_runs_conversation_id", "conversation_id"),
        Index("ix_generation_runs_assistant_id", "assistant_id"),
        Index("ix_generation_runs_model_config_id", "model_config_id"),
        Index("ix_generation_runs_embedding_config_id", "embedding_config_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    assistant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assistants.id", ondelete="RESTRICT"), nullable=False
    )
    model_config_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True
    )
    embedding_config_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_provider_configs.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    finish_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    retrieved_chunk_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PG_UUID(as_uuid=True)), nullable=False, server_default=text("'{}'::uuid[]")
    )
    rejected_citation_count: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    retrieval_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    time_to_first_token_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    total_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    # The provider call of this answer in usage accounting (ADR-031 §2); none before 0024 or without a call.
    usage_event_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ai_usage_events.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    finished_at: Mapped[datetime | None] = _ts()


# --- AI usage and costs (ADR-031, DATABASE_SCHEMA.md §7.4) ------------------------------------------------

MONEY = Numeric(24, 12)  # no float, no rounding: one cheap embedding costs ~$0.00000014
PRICE = Numeric(12, 6)  # per one million tokens


class ModelPriceModel(Base):
    """Price list with history: a change closes the row (``effective_to``) and adds a new one (ADR-031 §3)."""

    __tablename__ = "model_prices"
    __table_args__ = (
        CheckConstraint("match IN ('exact', 'prefix', 'any')", name="match"),
        CheckConstraint("source IN ('builtin', 'admin')", name="source"),
        CheckConstraint("currency = 'USD'", name="currency"),
        CheckConstraint("min_prompt_tokens >= 0", name="min_prompt_tokens"),
        CheckConstraint(
            "input_per_mtok >= 0 AND coalesce(cached_input_per_mtok, 0) >= 0 "
            "AND coalesce(cache_write_per_mtok, 0) >= 0 AND coalesce(output_per_mtok, 0) >= 0",
            name="non_negative",
        ),
        CheckConstraint("effective_to IS NULL OR effective_to > effective_from", name="period"),
        CheckConstraint("(match = 'any') = (model_id = '')", name="any_model"),
        CheckConstraint("char_length(model_id) <= 200", name="model_id_length"),
        Index("ix_model_prices_lookup", "provider_type", "model_id", "effective_from"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    provider_type: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    match: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'exact'"))
    min_prompt_tokens: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    input_per_mtok: Mapped[Decimal] = mapped_column(PRICE, nullable=False)
    cached_input_per_mtok: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    cache_write_per_mtok: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    output_per_mtok: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    currency: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'USD'"))
    effective_from: Mapped[datetime] = _ts(nullable=False)
    effective_to: Mapped[datetime | None] = _ts()
    source: Mapped[str] = mapped_column(Text(), nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


def _set_null(target: str) -> Mapped[Any]:
    return mapped_column(PG_UUID(as_uuid=True), ForeignKey(target, ondelete="SET NULL"), nullable=True)


class AIUsageEventModel(Base):
    """One provider call (ADR-031 §3). Append-only for the runtime role except the three cost columns.

    Token counts are the provider's own; there is no text of requests, answers, documents or prompts.
    """

    __tablename__ = "ai_usage_events"
    __table_args__ = (
        CheckConstraint(
            "operation IN ('chat_answer', 'query_embedding', 'document_embedding', 'embedding_profile_test', "
            "'evaluation', 'conversation_title')",
            name="operation",
        ),
        CheckConstraint("status IN ('succeeded', 'failed', 'cancelled')", name="status"),
        CheckConstraint("currency = 'USD'", name="currency"),
        CheckConstraint(
            "coalesce(input_tokens, 0) >= 0 AND coalesce(output_tokens, 0) >= 0 "
            "AND coalesce(cached_input_tokens, 0) >= 0 AND coalesce(cache_write_tokens, 0) >= 0 "
            "AND coalesce(reasoning_tokens, 0) >= 0 AND coalesce(compute_ms, 0) >= 0",
            name="counters",
        ),
        CheckConstraint(
            "tokens_unknown = (input_tokens IS NULL AND output_tokens IS NULL)", name="tokens_unknown"
        ),
        CheckConstraint("char_length(model_id) <= 200", name="model_id_length"),
        CheckConstraint("char_length(error_code) <= 64", name="error_code_length"),
        CheckConstraint("char_length(provider_request_id) <= 128", name="request_id_length"),
        UniqueConstraint("idempotency_key"),
        Index("ix_ai_usage_events_occurred_at", "occurred_at", postgresql_using="brin"),
        Index("ix_ai_usage_events_provider_id_occurred_at", "provider_id", "occurred_at"),
        Index("ix_ai_usage_events_user_id_occurred_at", "user_id", "occurred_at"),
        Index("ix_ai_usage_events_assistant_id_occurred_at", "assistant_id", "occurred_at"),
        Index("ix_ai_usage_events_knowledge_base_id_occurred_at", "knowledge_base_id", "occurred_at"),
        Index("ix_ai_usage_events_occurred_at_id", "occurred_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    occurred_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    operation: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    provider_id: Mapped[UUID | None] = _set_null("ai_providers.id")
    provider_type: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    model_config_id: Mapped[UUID | None] = _set_null("model_configs.id")
    embedding_profile_id: Mapped[UUID | None] = _set_null("embedding_provider_configs.id")
    user_id: Mapped[UUID | None] = _set_null("users.id")
    assistant_id: Mapped[UUID | None] = _set_null("assistants.id")
    conversation_id: Mapped[UUID | None] = _set_null("conversations.id")
    knowledge_base_id: Mapped[UUID | None] = _set_null("knowledge_bases.id")
    document_id: Mapped[UUID | None] = _set_null("documents.id")
    job_id: Mapped[UUID | None] = _set_null("ingestion_jobs.id")
    input_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    compute_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    tokens_unknown: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'USD'"))
    price_id: Mapped[UUID | None] = _set_null("model_prices.id")
    cost_calculated_at: Mapped[datetime | None] = _ts()
    provider_request_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text(), nullable=True)


class AIUsageRollupModel(Base):
    """Sums of events per hour (kept 8 days) or per day, rebuilt by window (ADR-031 §3)."""

    __tablename__ = "ai_usage_rollups"
    __table_args__ = (
        CheckConstraint("granularity IN ('hour', 'day')", name="granularity"),
        Index("ix_ai_usage_rollups_bucket", "granularity", "bucket_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=True)
    granularity: Mapped[str] = mapped_column(Text(), nullable=False)
    bucket_start: Mapped[datetime] = _ts(nullable=False)
    # Dimensions: plain IDs without foreign keys, so a deleted user or assistant keeps its history.
    provider_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    provider_type: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    operation: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    assistant_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    knowledge_base_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    event_count: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    tokens_unknown_count: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    cached_input_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    compute_ms: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    estimated_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cached_savings: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    unpriced_input_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    unpriced_output_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)


class UsageRecalculationJobModel(Base):
    """``POST /usage/prices/recalculate`` (ADR-031 §4); at most one queued or running."""

    __tablename__ = "usage_recalculation_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        CheckConstraint("period_to >= period_from", name="period"),
        CheckConstraint("events_updated >= 0", name="events_updated"),
        Index("ix_usage_recalculation_jobs_created_at", "created_at", "id"),
        Index(
            "uq_usage_recalculation_jobs_active",
            text("(true)"),
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    period_from: Mapped[date] = mapped_column(Date(), nullable=False)
    period_to: Mapped[date] = mapped_column(Date(), nullable=False)
    requested_by: Mapped[UUID | None] = _set_null("users.id")
    events_updated: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    started_at: Mapped[datetime | None] = _ts()
    finished_at: Mapped[datetime | None] = _ts()


class ProviderBillingSettingsModel(Base):
    """The billing admin key and sync state of one provider (ADR-031 §6)."""

    __tablename__ = "provider_billing_settings"
    __table_args__ = (
        CheckConstraint(
            "last_sync_status IS NULL OR last_sync_status IN ('ok', 'failed')", name="last_sync_status"
        ),
        # Only a typed error code is stored, never provider output.
        CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[a-z_]{1,64}$'", name="last_error_code"
        ),
        CheckConstraint("char_length(scope_filter) BETWEEN 1 AND 200", name="scope_filter_length"),
        CheckConstraint("consecutive_failures >= 0", name="consecutive_failures"),
        Index("uq_provider_billing_settings_secret_id", "admin_key_secret_id", unique=True),
    )

    provider_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ai_providers.id", ondelete="CASCADE"), primary_key=True
    )
    admin_key_secret_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("secret_references.id", ondelete="SET NULL"), nullable=True
    )
    scope_filter: Mapped[str | None] = mapped_column(Text(), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("true"))
    last_sync_at: Mapped[datetime | None] = _ts()
    last_sync_status: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=text("0"))
    data_complete_until: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class ProviderBillingCostModel(Base):
    """Normalized lines of a provider's billing report (ADR-031 §6); a sync rewrites its days."""

    __tablename__ = "provider_billing_costs"
    __table_args__ = (
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("char_length(line_item) BETWEEN 1 AND 300", name="line_item_length"),
        CheckConstraint("char_length(scope) <= 200", name="scope_length"),
        Index(
            "uq_provider_billing_costs_line",
            "provider_id",
            "day",
            "line_item",
            "token_type",
            "scope",
            "currency",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_provider_billing_costs_day", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=True)
    provider_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ai_providers.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date(), nullable=False)
    model_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    line_item: Mapped[str] = mapped_column(Text(), nullable=False)
    token_type: Mapped[str | None] = mapped_column(Text(), nullable=True)
    scope: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("''"))
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(Text(), nullable=False)
    fetched_at: Mapped[datetime] = _ts(nullable=False)


class UsageLimitModel(Base):
    """A monthly spending limit of one scope and target (ADR-031 §9)."""

    __tablename__ = "usage_limits"
    __table_args__ = (
        CheckConstraint("scope IN ('instance', 'provider', 'assistant', 'user')", name="scope"),
        CheckConstraint("(scope = 'instance') = (scope_id IS NULL)", name="scope_target"),
        CheckConstraint("period = 'month'", name="period"),
        CheckConstraint("amount > 0 AND amount <= 1000000000000", name="amount"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint(
            "cardinality(thresholds) BETWEEN 1 AND 10 AND 1 <= ALL (thresholds) AND 100 >= ALL (thresholds)",
            name="thresholds",
        ),
        Index("uq_usage_limits_target", "scope", "scope_id", unique=True, postgresql_nulls_not_distinct=True),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    scope: Mapped[str] = mapped_column(Text(), nullable=False)
    scope_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    period: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'month'"))
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(Text(), nullable=False, server_default=text("'USD'"))
    hard: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("false"))
    thresholds: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger()), nullable=False, server_default=text("'{50,80,100}'")
    )
    notify_email: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=text("true"))
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts(nullable=False, default_now=True)
    updated_at: Mapped[datetime] = _ts(nullable=False, default_now=True)


class UsageLimitAlertModel(Base):
    """A threshold of a limit that fired in a calendar month: it fires once."""

    __tablename__ = "usage_limit_alerts"
    __table_args__ = (CheckConstraint("threshold BETWEEN 1 AND 100", name="threshold"),)

    limit_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("usage_limits.id", ondelete="CASCADE"), primary_key=True
    )
    month: Mapped[date] = mapped_column(Date(), primary_key=True)
    threshold: Mapped[int] = mapped_column(SmallInteger(), primary_key=True)
    fired_at: Mapped[datetime] = _ts(nullable=False)


class NotificationModel(Base):
    """One's own in-app notification (ADR-031 §9); ``params`` holds IDs, percents and amounts only."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('usage_limit_threshold', 'usage_limit_reached', 'billing_sync_failed')", name="kind"
        ),
        Index("ix_notifications_user_created", "user_id", "created_at", "id"),
        Index("ix_notifications_unread", "user_id", postgresql_where=text("read_at IS NULL")),
        Index("ix_notifications_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text(), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _ts(nullable=False)
    read_at: Mapped[datetime | None] = _ts()

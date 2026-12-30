"""Application errors. Transport-agnostic: the API maps them to problem details (ADR-010)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from plummy.domain.local_models import ModelUsage


class ApplicationError(Exception):
    """Base class. ``code`` is the stable machine-readable code; messages never contain secrets."""

    code: str = "bad_request"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.__class__.__doc__ or self.code)
        self.message = message

    def extensions(self) -> Mapping[str, str | list[str]]:
        """Extra problem-details members (RFC 9457); identifiers only, never secrets or content."""
        return {}


class AuthenticationRequiredError(ApplicationError):
    """No valid session: missing, unknown, expired, or the user can no longer sign in."""

    code = "unauthenticated"


class SessionRevokedError(AuthenticationRequiredError):
    """The session was revoked."""

    code = "session_revoked"


class InvalidCredentialsError(ApplicationError):
    """Same error for an unknown email, a wrong password and a disabled or deleted user."""

    code = "invalid_credentials"


class PermissionDeniedError(ApplicationError):
    """The user lacks a required permission."""

    code = "permission_denied"


class NotFoundError(ApplicationError):
    """The resource does not exist or is not visible to the caller."""

    code = "not_found"


class ConflictError(ApplicationError):
    """The operation conflicts with the current state."""

    code = "conflict"


class RateLimitedError(ApplicationError):
    """Too many attempts."""

    code = "rate_limited"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many attempts. Try again later.")
        self.retry_after_seconds = max(1, retry_after_seconds)


class UsageLimitReachedError(ApplicationError):
    """A hard spending limit is used up for this month (ADR-031 §9): no new provider calls."""

    code = "usage_limit_reached"

    def __init__(self, scope: str) -> None:
        super().__init__("The monthly spending limit is reached. Contact your administrator.")
        self.scope = scope

    def extensions(self) -> dict[str, str]:
        return {"limit_scope": self.scope}


class PayloadTooLargeError(ApplicationError):
    """The upload exceeds the size limit."""

    code = "payload_too_large"


class UnsupportedMediaTypeError(ApplicationError):
    """The file is not one of the supported formats (decided by its content)."""

    code = "unsupported_media_type"


class ServiceUnavailableError(ApplicationError):
    """A required dependency (database, Redis) is unavailable."""

    code = "service_unavailable"


class SetupAlreadyCompletedError(ApplicationError):
    """The instance is already initialized."""

    code = "setup_already_completed"


class SetupTokenInvalidError(ApplicationError):
    """The bootstrap token is wrong, expired or already used."""

    code = "setup_token_invalid"


class SetupStepError(ConflictError):
    """A wizard step needs an earlier one first (ADR-028 §3)."""

    code = "setup_step_unavailable"


class SetupMailNotVerifiedError(SetupStepError):
    """Send a test message with the mail settings before this step."""

    code = "setup_mail_not_verified"


class SetupAdministratorMissingError(SetupStepError):
    """Enter the administrator account before this step."""

    code = "setup_administrator_missing"


class SetupCodeInvalidError(ApplicationError):
    """The email code is wrong, expired or used up; ``attempts_left`` 0 means: ask for a new code."""

    code = "setup_code_invalid"

    def __init__(self, attempts_left: int) -> None:
        super().__init__("The code is invalid or has expired.")
        self.attempts_left = attempts_left

    def extensions(self) -> dict[str, str]:
        return {"attempts_left": str(self.attempts_left)}


class MailNotConfiguredError(ConflictError):
    """Outgoing mail is not configured."""

    code = "mail_not_configured"


class MailManagedByServerError(ConflictError):
    """The mail settings come from the server configuration (SMTP_*) and cannot be changed here."""

    code = "mail_managed_by_server"


class ConnectorManagedByServerError(ConflictError):
    """The OAuth client of this source type comes from the server configuration and cannot be changed here."""

    code = "connector_managed_by_server"


class MailTestFailedError(ApplicationError):
    """The test message was not delivered. ``reason`` is a fixed code, never the relay's answer."""

    code = "mail_test_failed"

    def __init__(self, reason: str, smtp_code: int | None = None) -> None:
        super().__init__("The test message was not delivered.")
        self.reason, self.smtp_code = reason, smtp_code

    def extensions(self) -> dict[str, str]:
        extra = {"reason": self.reason}
        if self.smtp_code is not None:
            extra["smtp_code"] = str(self.smtp_code)
        return extra


class WebSetupDisabledError(NotFoundError):
    """Web setup is disabled (SETUP_MODE=cli_only)."""


class InvalidInputError(ApplicationError):
    """A field failed a business rule (email, display name, password policy)."""

    code = "validation_error"
    location = "body"  # where ``field`` lives: ``body`` or ``query``

    def __init__(self, field: str, error_code: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.error_code = error_code


class InvalidQueryParameterError(InvalidInputError):
    """A query parameter is unknown or invalid (ADR-014)."""

    code = "invalid_query_parameter"
    location = "query"


class EmailTakenError(ConflictError):
    """Another user already has this email."""

    code = "email_taken"


class GroupNameTakenError(ConflictError):
    """Another group already has this name."""

    code = "group_name_taken"


class LastAdministratorError(ConflictError):
    """The change would leave the instance without an active administrator."""

    code = "last_administrator"


class SelfModificationError(ConflictError):
    """Administrators cannot disable or delete their own account."""

    code = "cannot_modify_self"


class InvalidUserStateError(ConflictError):
    """The operation is not allowed in the user's current state."""

    code = "invalid_user_state"


class PasswordLoginDisabledError(PermissionDeniedError):
    """Sign-in with a password is turned off on this installation; sign in through the identity provider."""

    code = "password_login_disabled"


class PasswordNotSetError(ConflictError):
    """This account signs in through the identity provider only and has no password to change."""

    code = "password_not_set"


class ActivationTokenInvalidError(ApplicationError):
    """The activation link is invalid, expired or already used."""

    code = "activation_token_invalid"


class PasswordResetTokenInvalidError(ApplicationError):
    """The password reset link is invalid, expired, already used or replaced (ADR-027 §3)."""

    code = "password_reset_token_invalid"


class ProviderNameTakenError(ConflictError):
    """Another AI provider already has this name."""

    code = "provider_name_taken"


class ProviderInUseError(ConflictError):
    """The provider is still used by an embedding profile or, through a chat model, by an assistant."""

    code = "provider_in_use"


class ModelIdTakenError(ConflictError):
    """The provider already has a model config with this model ID."""

    code = "model_id_taken"


class EmbeddingProfileNameTakenError(ConflictError):
    """Another embedding profile already has this name."""

    code = "embedding_profile_name_taken"


class EmbeddingProfileInUseError(ConflictError):
    """A knowledge base or a running migration uses the embedding profile: its vectors are needed."""

    code = "embedding_profile_in_use"


class EmbeddingMigrationRunningError(ConflictError):
    """A knowledge base is being moved to another embedding profile; wait for it or cancel the move."""

    code = "embedding_migration_running"


class EmbeddingMigrationGroupError(ConflictError):
    """An assistant searches its knowledge bases with one embedding profile: all of them move together."""

    code = "embedding_migration_incomplete_group"

    def __init__(self, missing: Sequence[UUID], assistants: Sequence[UUID]) -> None:
        super().__init__()
        self.missing, self.assistants = missing, assistants

    def extensions(self) -> dict[str, str | list[str]]:
        return {
            "missing_knowledge_base_ids": [str(item) for item in self.missing],
            "assistant_ids": [str(item) for item in self.assistants],
        }


class LocalModelNotInstalledError(ConflictError):
    """The local embedding model has to be downloaded first."""

    code = "local_model_not_installed"


class LocalModelInUseError(ConflictError):
    """Knowledge bases search with the local model, or new ones would: its files are needed."""

    code = "local_model_in_use"

    def __init__(self, usage: ModelUsage) -> None:
        super().__init__()
        self.usage = usage

    def extensions(self) -> dict[str, str | list[str]]:
        return {"knowledge_base_ids": [str(item) for item in self.usage.knowledge_base_ids]}


class LocalModelBusyError(ConflictError):
    """The local model is working on requests. Try again when they are done."""

    code = "local_model_busy"


class LocalModelOperationRunningError(ConflictError):
    """The local model is being installed or deleted."""

    code = "local_model_operation_running"


class SettingManagedByServerError(ConflictError):
    """The server configuration sets this value; it cannot be changed here."""

    code = "setting_managed_by_server"

    def __init__(self, variable: str) -> None:
        super().__init__()
        self.variable = variable

    def extensions(self) -> dict[str, str | list[str]]:
        return {"variable": self.variable}


class EmbeddingServiceUnavailableError(ServiceUnavailableError):
    """The service that runs the local model does not answer; it is started with its Compose profile."""

    code = "embedding_service_unavailable"


class LocalModelRuntimeError(ServiceUnavailableError):
    """The local model could not be loaded or stopped; ``reason`` is a fixed code."""

    code = "local_model_runtime_failed"

    def __init__(self, reason: str) -> None:
        super().__init__()
        self.reason = reason

    def extensions(self) -> dict[str, str | list[str]]:
        return {"reason": self.reason}


class KnowledgeBaseNameTakenError(ConflictError):
    """Another knowledge base already has this name."""

    code = "knowledge_base_name_taken"


class AssistantNameTakenError(ConflictError):
    """Another assistant already has this name."""

    code = "assistant_name_taken"


class ModelInUseError(ConflictError):
    """A live assistant uses the chat model."""

    code = "model_in_use"


class AssistantUnavailableError(PermissionDeniedError):
    """The caller can no longer use the assistant of this conversation (ADR-005): the history stays
    readable, new messages are refused."""

    code = "assistant_unavailable"


class GenerationInProgressError(ConflictError):
    """The conversation is still being answered: a new message waits for that answer (ADR-039 §4)."""

    code = "generation_in_progress"

    def __init__(self, generation_run_id: str) -> None:
        super().__init__("An answer in this conversation is still being written.")
        self.generation_run_id = generation_run_id

    def extensions(self) -> dict[str, str]:
        return {"generation_run_id": self.generation_run_id}


class GenerationFinishedError(ConflictError):
    """The answer is finished and its events are gone: read the messages instead (ADR-039 §2)."""

    code = "generation_finished"


class MessageAlreadySentError(ConflictError):
    """A message with this ``client_message_id`` was already sent (ADR-019 §6)."""

    code = "message_already_sent"

    def __init__(self, user_message_id: str, assistant_message_id: str | None) -> None:
        super().__init__("This message was already sent.")
        self.user_message_id = user_message_id
        self.assistant_message_id = assistant_message_id

    def extensions(self) -> dict[str, str]:
        members = {"user_message_id": self.user_message_id}
        if self.assistant_message_id is not None:
            members["assistant_message_id"] = self.assistant_message_id
        return members


class ChatModelUnavailableError(ConflictError):
    """The chat model of the assistant or its provider is disabled or deleted."""

    code = "model_unavailable"


class ReindexRequiredError(ConflictError):
    """Changing the model or vector space of an embedding profile needs a new profile and a reindex."""

    code = "reindex_required"


class OriginalNotViewableError(ConflictError):
    """Only PDF originals can be opened; other formats are read through the source viewer."""

    code = "original_not_viewable"


class InvalidStateError(ConflictError):
    """The operation is not allowed in the current state of the resource."""

    code = "invalid_state"


class EndpointNotAllowedError(InvalidInputError):
    """The provider ``base_url`` does not pass the instance network policy (ADR-007)."""

    code = "endpoint_not_allowed"

    def __init__(self, reason: str) -> None:
        super().__init__("base_url", reason, "Endpoint is not allowed by instance network policy.")


class UpstreamProviderError(ApplicationError):
    """An AI provider call needed by the request failed (``502 provider_error``). ``reason`` is the typed
    provider code for logs; the response carries no provider output."""

    code = "provider_error"

    def __init__(self, reason: str, message: str = "The AI provider request failed.") -> None:
        super().__init__(message)
        self.reason = reason


class UpstreamTimeoutError(UpstreamProviderError):
    code = "provider_timeout"


class UpstreamEgressDeniedError(UpstreamProviderError):
    code = "egress_denied"


class UsageRecalculationRunningError(ConflictError):
    """Another cost recalculation is queued or running (ADR-031 §4)."""

    code = "usage_recalculation_running"


class PriceConflictError(ConflictError):
    """A price of the same model and tier already starts at or after this date."""

    code = "price_conflict"


class PriceClosedError(ConflictError):
    """The price has ended; change the current one."""

    code = "price_closed"

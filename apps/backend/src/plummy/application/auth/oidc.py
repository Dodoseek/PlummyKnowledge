"""Sign-in through the organization's OpenID Connect provider (ADR-026 §2, §4, §7): start and callback.

The start keeps ``state``, ``nonce`` and the PKCE verifier server-side (Redis, under SHA-256 of ``state``)
together with SHA-256 of a random cookie that binds the sign-in to the browser that started it. The callback
takes the record once, checks the binding, has the provider exchange the code and verify the ID token, and
then matches the user by (``iss``, ``sub``) only; the email is used on the first sign-in alone, and only when
the provider vouches for it and its domain is allowed. Every refusal ends in a fixed error code for the
login page and an audit entry; no code, token, ``state``, ``nonce`` or provider text is stored or logged.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from uuid import UUID

from plummy.application.auth.sessions import IssuedSession, SessionIssuer
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import NotFoundError, ServiceUnavailableError
from plummy.application.ports import (
    Clock,
    IdentityClaims,
    IdentityExchangeRejectedError,
    IdentityProvider,
    IdentityProviderError,
    IdentityProviderUnavailableError,
    IdentityTokenInvalidError,
    PendingSignIn,
    SignInStateStore,
    SignInStateUnavailableError,
    UniqueViolationError,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.security import ClientInfo
from plummy.application.sources.oauth import (
    STATE_TTL_SECONDS,
    code_challenge,
    new_code_verifier,
    new_state,
    plausible_state,
    state_key,
)
from plummy.core.config import OidcProvisioning
from plummy.core.ids import new_id
from plummy.domain.audit import ActorType, AuditAction, AuditEntry, AuditOutcome
from plummy.domain.identity import (
    AuthMethod,
    InvalidDisplayNameError,
    InvalidEmailError,
    SystemRole,
    User,
    UserIdentity,
    UserStatus,
    canonical_login_email,
    normalize_display_name,
    normalize_email,
)
from plummy.domain.secrets import SecretValue

logger = logging.getLogger(__name__)

# Where a sign-in may return: fixed application paths only, so the callback is not an open redirect.
RETURN_PATHS: Final = frozenset({"/", "/chat", "/assistants", "/knowledge-bases", "/account"})
DEFAULT_RETURN_PATH: Final = "/"
BINDING_BYTES: Final = 32
NONCE_BYTES: Final = 32
MAX_CODE_LENGTH: Final = 2048
MAX_BINDING_LENGTH: Final = 128


class SignInError(StrEnum):
    """The ``error`` codes of ``/login`` after a refused callback (API_CONTRACTS, ADR-026 §2)."""

    FAILED = "oidc_failed"
    DENIED = "oidc_denied"
    NOT_LINKED = "oidc_not_linked"
    EMAIL_UNVERIFIED = "oidc_email_unverified"
    USER_DISABLED = "oidc_user_disabled"


def safe_return_path(value: str | None) -> str:
    return value if value in RETURN_PATHS else DEFAULT_RETURN_PATH


def login_error_path(error: SignInError) -> str:
    return f"/login?error={error.value}"


def binding_hash(binding: str) -> str:
    return hashlib.sha256(binding.encode("utf-8")).hexdigest()


def _subject_hash(subject: str) -> str:
    """Audit never holds the provider's subject itself (ADR-026 §7)."""
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def _plausible_binding(value: str | None) -> bool:
    return (
        value is not None
        and 16 <= len(value) <= MAX_BINDING_LENGTH
        and all(char.isascii() and (char.isalnum() or char in "-_") for char in value)
    )


@dataclass(frozen=True, slots=True)
class OidcPolicy:
    """The part of Instance Settings the use cases need (ADR-026 §1, §4)."""

    issuer: str
    redirect_uri: str
    provisioning: OidcProvisioning
    allowed_email_domains: frozenset[str]


@dataclass(frozen=True, slots=True)
class StartedSignIn:
    """``redirect`` is the provider's authorization URL, or the login page when the provider is unreachable;
    ``binding`` is the value of the binding cookie (``None``: set no cookie)."""

    redirect: str
    binding: str | None


class StartSignIn:
    """``GET /auth/oidc/start``."""

    def __init__(
        self,
        provider: IdentityProvider | None,
        policy: OidcPolicy | None,
        states: SignInStateStore,
        throttle: AttemptThrottle,
        clock: Clock,
    ) -> None:
        self._provider, self._policy = provider, policy
        self._states, self._throttle, self._clock = states, throttle, clock

    @property
    def enabled(self) -> bool:
        return self._provider is not None and self._policy is not None

    async def execute(self, client: ClientInfo, *, return_to: str | None) -> StartedSignIn:
        if self._provider is None or self._policy is None:
            raise NotFoundError()
        await self._throttle.before_oidc_start(ip_address=client.ip_address)
        state, nonce, verifier = new_state(), secrets.token_urlsafe(NONCE_BYTES), new_code_verifier()
        binding = secrets.token_urlsafe(BINDING_BYTES)
        try:
            url = await self._provider.authorization_url(
                state=state,
                nonce=nonce,
                code_challenge=code_challenge(verifier),
                redirect_uri=self._policy.redirect_uri,
            )
        except IdentityProviderError as exc:
            logger.warning("sign-in not started: identity provider unavailable", extra={"reason": str(exc)})
            return StartedSignIn(redirect=login_error_path(SignInError.FAILED), binding=None)
        pending = PendingSignIn(
            nonce=nonce,
            code_verifier=verifier,
            return_path=safe_return_path(return_to),
            binding_hash=binding_hash(binding),
            created_at=self._clock.now(),
        )
        try:
            await self._states.put(state_key(state), pending, ttl_seconds=STATE_TTL_SECONDS)
        except SignInStateUnavailableError:
            raise ServiceUnavailableError() from None
        return StartedSignIn(redirect=url, binding=binding)


@dataclass(frozen=True, slots=True)
class SignInCallback:
    state: str | None
    code: str | None
    error: str | None
    binding: str | None  # the binding cookie of this browser
    client: ClientInfo
    previous_token: str | None = None


@dataclass(frozen=True, slots=True)
class SignInResult:
    """Where the browser goes next; ``session`` is set only on success."""

    redirect: str
    session: IssuedSession | None


class _RefusedError(Exception):
    def __init__(
        self,
        error: SignInError,
        reason: str,
        *,
        user_id: UUID | None = None,
        claims: IdentityClaims | None = None,
        outcome: AuditOutcome = AuditOutcome.DENIED,
    ) -> None:
        super().__init__(reason)
        self.error, self.reason, self.user_id = error, reason, user_id
        self.claims, self.outcome = claims, outcome


@dataclass(frozen=True, slots=True)
class _SignedIn:
    user: User
    identity: UserIdentity
    created: bool = False
    activated: bool = False
    linked: bool = False


class CompleteSignIn:
    """``GET /auth/oidc/callback``."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        provider: IdentityProvider | None,
        policy: OidcPolicy | None,
        states: SignInStateStore,
        throttle: AttemptThrottle,
        issuer: SessionIssuer,
    ) -> None:
        self._uow, self._clock = uow, clock
        self._provider, self._policy = provider, policy
        self._states, self._throttle, self._issuer = states, throttle, issuer

    async def execute(self, callback: SignInCallback) -> SignInResult:
        if self._provider is None or self._policy is None:
            raise NotFoundError()
        await self._throttle.before_oidc_callback(ip_address=callback.client.ip_address)
        try:
            pending = await self._pending(callback)
            claims = await self._authenticate(self._provider, self._policy, callback, pending)
            issued = await self._sign_in(self._policy, callback, claims)
        except _RefusedError as refused:
            logger.info("sign-in through the identity provider refused", extra={"reason": refused.reason})
            await self._record_refusal(callback.client, refused)
            return SignInResult(redirect=login_error_path(refused.error), session=None)
        return SignInResult(redirect=pending.return_path, session=issued)

    async def _pending(self, callback: SignInCallback) -> PendingSignIn:
        if not plausible_state(callback.state):
            raise _RefusedError(SignInError.FAILED, "state_invalid")
        assert callback.state is not None  # noqa: S101 - checked by plausible_state
        try:
            pending = await self._states.take(state_key(callback.state))
        except SignInStateUnavailableError:
            raise _RefusedError(
                SignInError.FAILED, "state_unavailable", outcome=AuditOutcome.FAILURE
            ) from None
        if pending is None:
            raise _RefusedError(SignInError.FAILED, "state_invalid")
        # The binding cookie proves this browser started the sign-in (login CSRF, ADR-026 §2).
        if not _plausible_binding(callback.binding) or not hmac.compare_digest(
            binding_hash(callback.binding or ""), pending.binding_hash
        ):
            raise _RefusedError(SignInError.FAILED, "binding_mismatch")
        if callback.error is not None:
            if callback.error == "access_denied":
                raise _RefusedError(SignInError.DENIED, "access_denied")
            raise _RefusedError(SignInError.FAILED, "provider_error")
        if not callback.code or len(callback.code) > MAX_CODE_LENGTH:
            raise _RefusedError(SignInError.FAILED, "code_missing")
        return pending

    async def _authenticate(
        self,
        provider: IdentityProvider,
        policy: OidcPolicy,
        callback: SignInCallback,
        pending: PendingSignIn,
    ) -> IdentityClaims:
        assert callback.code is not None  # noqa: S101 - checked by _pending
        try:
            claims = await provider.authenticate(
                SecretValue(callback.code),
                code_verifier=SecretValue(pending.code_verifier),
                nonce=pending.nonce,
                redirect_uri=policy.redirect_uri,
            )
        except IdentityProviderUnavailableError:
            raise _RefusedError(
                SignInError.FAILED, "provider_unavailable", outcome=AuditOutcome.FAILURE
            ) from None
        except IdentityExchangeRejectedError:
            raise _RefusedError(SignInError.FAILED, "code_rejected") from None
        except IdentityTokenInvalidError:
            raise _RefusedError(SignInError.FAILED, "token_invalid") from None
        except IdentityProviderError:
            raise _RefusedError(SignInError.FAILED, "provider_error") from None
        if claims.issuer != policy.issuer:
            raise _RefusedError(SignInError.FAILED, "token_invalid")
        return claims

    async def _sign_in(
        self, policy: OidcPolicy, callback: SignInCallback, claims: IdentityClaims
    ) -> IssuedSession:
        now = self._clock.now()
        email = canonical_login_email(claims.email) if claims.email else None
        async with self._uow() as uow:
            signed_in = await self._match(uow, policy, claims, email)
            if signed_in.linked:
                try:
                    await uow.identities.add(signed_in.identity)
                except UniqueViolationError:
                    # A concurrent first sign-in of the same identity or user won.
                    raise _RefusedError(
                        SignInError.FAILED, "identity_conflict", user_id=signed_in.user.id, claims=claims
                    ) from None
            else:
                await uow.identities.record_login(signed_in.identity.id, at=now, email=email)
            user = signed_in.user
            issued = await self._issuer.issue(
                uow,
                user,
                now=now,
                client=callback.client,
                previous_token=callback.previous_token,
                auth_method=AuthMethod.OIDC,
            )
            await uow.users.record_login(user.id, at=now, new_password_hash=None)
            await self._record_success(uow, callback.client, signed_in, claims, issued)
            await uow.commit()
        return issued

    async def _match(
        self, uow: UnitOfWork, policy: OidcPolicy, claims: IdentityClaims, email: str | None
    ) -> _SignedIn:
        """The linked user, or the first sign-in's link or provisioning (ADR-026 §4). Locks the user row."""
        identity = await uow.identities.get_by_subject(claims.issuer, claims.subject)
        if identity is not None:
            user = await uow.users.get_for_update(identity.user_id)
            if user is None or user.deleted_at is not None or user.status is not UserStatus.ACTIVE:
                raise _RefusedError(
                    SignInError.USER_DISABLED, "inactive", user_id=identity.user_id, claims=claims
                )
            return _SignedIn(user=user, identity=identity)
        if email is None or not claims.email_verified:
            raise _RefusedError(SignInError.EMAIL_UNVERIFIED, "email_unverified", claims=claims)
        if policy.allowed_email_domains and email.rpartition("@")[2] not in policy.allowed_email_domains:
            raise _RefusedError(SignInError.NOT_LINKED, "domain_not_allowed", claims=claims)
        existing = await self._link_existing(uow, claims, email)
        if existing is None:
            if policy.provisioning is not OidcProvisioning.AUTO:
                raise _RefusedError(SignInError.NOT_LINKED, "no_user", claims=claims)
            user, created, activated = await self._provision(uow, claims), True, False
        else:
            (user, activated), created = existing, False
        now = self._clock.now()
        identity = UserIdentity(
            id=new_id(),
            user_id=user.id,
            issuer=claims.issuer,
            subject=claims.subject,
            email=email,
            created_at=now,
            last_login_at=now,
        )
        return _SignedIn(user=user, identity=identity, created=created, activated=activated, linked=True)

    async def _link_existing(
        self, uow: UnitOfWork, claims: IdentityClaims, email: str
    ) -> tuple[User, bool] | None:
        """The user created by an administrator with this email, and whether it was activated now."""
        found = await uow.users.get_by_email(email)
        if found is None:
            return None
        user = await uow.users.get_for_update(found.id)
        if user is None or user.deleted_at is not None:
            return None
        if user.status is UserStatus.DISABLED:
            raise _RefusedError(SignInError.USER_DISABLED, "inactive", user_id=user.id, claims=claims)
        if await uow.identities.get_for_user(user.id, claims.issuer) is not None:
            # The account is linked to another subject of this provider: a reused or changed email at the
            # provider must not open it.
            raise _RefusedError(
                SignInError.NOT_LINKED, "linked_to_another_subject", user_id=user.id, claims=claims
            )
        activated = False
        if user.status is UserStatus.INVITED:
            # The provider replaces the activation link (ADR-026 §4): no password is set.
            user.status = UserStatus.ACTIVE
            await uow.users.update(user, at=self._clock.now())
            await uow.activations.delete(user.id)
            activated = True
        return user, activated

    async def _provision(self, uow: UnitOfWork, claims: IdentityClaims) -> User:
        """``auto``: a new active user without a password and with the ``member`` role (no KB access)."""
        try:
            email = normalize_email(claims.email or "")
        except InvalidEmailError:
            raise _RefusedError(SignInError.NOT_LINKED, "email_invalid", claims=claims) from None
        try:
            display_name = normalize_display_name(claims.name or "")
        except InvalidDisplayNameError:
            display_name = email
        user = User(
            id=new_id(),
            email=email,
            display_name=display_name,
            password_hash=None,
            status=UserStatus.ACTIVE,
            created_at=self._clock.now(),
        )
        try:
            await uow.users.add(user)
        except UniqueViolationError:
            raise _RefusedError(SignInError.FAILED, "email_conflict", claims=claims) from None
        await uow.roles.assign(user.id, SystemRole.MEMBER.value, granted_by=None)
        return user

    async def _record_success(
        self,
        uow: UnitOfWork,
        client: ClientInfo,
        signed_in: _SignedIn,
        claims: IdentityClaims,
        issued: IssuedSession,
    ) -> None:
        user_id = signed_in.user.id

        def entry(
            action: AuditAction, target_type: str, target_id: UUID, details: dict[str, str]
        ) -> AuditEntry:
            return AuditEntry(
                action=action,
                outcome=AuditOutcome.SUCCESS,
                actor_type=ActorType.USER,
                actor_user_id=user_id,
                target_type=target_type,
                target_id=target_id,
                ip_address=client.ip_address,
                user_agent=client.user_agent,
                details=dict(details),
            )

        if signed_in.created:
            details = {"source": "oidc", "roles": SystemRole.MEMBER.value, "status": UserStatus.ACTIVE.value}
            await uow.audit.record(entry(AuditAction.USER_CREATED, "user", user_id, details))
        if signed_in.activated:
            await uow.audit.record(entry(AuditAction.USER_ACTIVATED, "user", user_id, {"method": "oidc"}))
        if signed_in.linked:
            await uow.audit.record(
                entry(AuditAction.USER_IDENTITY_LINKED, "user", user_id, _identity_details(claims))
            )
        await uow.audit.record(
            entry(
                AuditAction.AUTH_LOGIN_SUCCEEDED,
                "session",
                issued.context.session_id,
                {"method": AuthMethod.OIDC.value},
            )
        )

    async def _record_refusal(self, client: ClientInfo, refused: _RefusedError) -> None:
        details = {"method": AuthMethod.OIDC.value, "reason": refused.reason}
        if refused.claims is not None:
            details.update(_identity_details(refused.claims))
        async with self._uow() as uow:
            await uow.audit.record(
                AuditEntry(
                    action=AuditAction.AUTH_LOGIN_FAILED,
                    outcome=refused.outcome,
                    actor_type=ActorType.ANONYMOUS,
                    target_type="user" if refused.user_id else None,
                    target_id=refused.user_id,
                    ip_address=client.ip_address,
                    user_agent=client.user_agent,
                    details=dict(details),
                )
            )
            await uow.commit()


def _identity_details(claims: IdentityClaims) -> dict[str, str]:
    """``iss``, a hash of ``sub`` and the email domain: never the email, the name or other claims."""
    details = {"issuer": claims.issuer, "subject_sha256": _subject_hash(claims.subject)}
    if claims.email and "@" in claims.email:
        details["email_domain"] = claims.email.rpartition("@")[2].lower()
    return details

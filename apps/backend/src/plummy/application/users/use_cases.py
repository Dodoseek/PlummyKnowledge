"""User management by administrators (API_CONTRACTS.md §2.4, ADR-015).

Invariants enforced here, not in routers:
- every operation checks permissions from the verified session;
- the instance always keeps at least one active administrator: changes that could remove one take a row lock
  on the ``admin`` role first, so concurrent requests are serialized;
- administrators cannot disable or delete their own account.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from plummy.application.audit import by_user, joined
from plummy.application.errors import (
    EmailTakenError,
    InvalidInputError,
    InvalidUserStateError,
    LastAdministratorError,
    MailNotConfiguredError,
    NotFoundError,
    PasswordLoginDisabledError,
    SelfModificationError,
)
from plummy.application.pagination import Page, PageRequest
from plummy.application.ports import (
    Clock,
    SetChange,
    UniqueViolationError,
    UnitOfWork,
    UnitOfWorkFactory,
    UserQuery,
)
from plummy.application.security import ClientInfo, SecurityContext
from plummy.application.setup.validation import validate_email
from plummy.core.ids import new_id
from plummy.core.security import generate_token, hash_token
from plummy.domain.audit import AuditAction
from plummy.domain.identity import (
    AuthMethod,
    Group,
    InvalidDisplayNameError,
    Permission,
    SessionRevokeReason,
    SystemRole,
    User,
    UserIdentity,
    UserStatus,
    normalize_display_name,
)

ACTIVATION_TOKEN_TTL = timedelta(hours=72)
ACTIVATION_PATH = "/activate"
ADMIN = SystemRole.ADMIN.value
USER_NOT_FOUND = "User not found."


@dataclass(frozen=True, slots=True)
class UserView:
    user: User
    roles: frozenset[str]


@dataclass(frozen=True, slots=True)
class UserDetails:
    user: User
    roles: frozenset[str]
    groups: list[Group] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ActivationLink:
    """Shown once to the administrator; the token itself is never stored or logged."""

    url: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CreatedUser:
    details: UserDetails
    # None: password sign-in is off (the user signs in through the IdP), or the link goes out by email.
    activation: ActivationLink | None
    invitation_queued: bool = False


class AccountMailer(Protocol):
    """Messages about accounts through ``worker-mail`` (ADR-028 §5); identifiers only, never a token."""

    async def require_configured(self) -> None: ...

    async def invite(self, user_id: UUID, *, by: UUID) -> None: ...

    async def email_changed(self, user_id: UUID, *, old_email: str) -> None: ...


class ActivationLinks:
    """Issues tokens and builds ``{PUBLIC_URL}/activate#token=…`` (a fragment is never sent to servers)."""

    def __init__(
        self, public_url: str | None, ttl: timedelta = ACTIVATION_TOKEN_TTL, *, enabled: bool = True
    ) -> None:
        self._base = (public_url or "").rstrip("/")
        self._ttl = ttl
        # ``PASSWORD_LOGIN_ENABLED=false`` (ADR-026 §6): no links, invited users sign in through the IdP.
        self.enabled = enabled

    async def issue(self, uow: UnitOfWork, user_id: UUID, *, now: datetime, by: UUID) -> ActivationLink:
        token = generate_token()
        expires_at = now + self._ttl
        await uow.activations.put(user_id, hash_token(token), expires_at=expires_at, created_by=by)
        return ActivationLink(url=f"{self._base}{ACTIVATION_PATH}#token={token}", expires_at=expires_at)


def validate_display_name(value: str, *, field: str = "display_name") -> str:
    try:
        return normalize_display_name(value)
    except InvalidDisplayNameError as exc:
        raise InvalidInputError(field, "invalid_display_name", str(exc)) from None


async def validate_role_keys(uow: UnitOfWork, keys: frozenset[str], *, field: str = "roles") -> None:
    unknown = keys - await uow.roles.existing_keys()
    if unknown:
        raise InvalidInputError(field, "unknown_role", f"Unknown roles: {', '.join(sorted(unknown))}.")


async def _load_user(uow: UnitOfWork, user_id: UUID, *, for_update: bool = False) -> User:
    user = await (uow.users.get_for_update(user_id) if for_update else uow.users.get(user_id))
    if user is None or user.deleted_at is not None:
        raise NotFoundError(USER_NOT_FOUND)
    return user


async def _details(uow: UnitOfWork, user: User) -> UserDetails:
    return UserDetails(
        user=user,
        roles=await uow.roles.user_role_keys(user.id),
        groups=await uow.groups.groups_of_user(user.id),
    )


async def _ensure_another_administrator(uow: UnitOfWork, user: User) -> None:
    """Raise if ``user`` is the last active administrator. Call after ``lock_administrators``."""
    if user.status is not UserStatus.ACTIVE or user.deleted_at is not None:
        return
    if ADMIN not in await uow.roles.user_role_keys(user.id):
        return
    if await uow.roles.count_active_administrators(excluding=user.id) == 0:
        raise LastAdministratorError("The instance must keep at least one active administrator.")


class ListUsers:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, query: UserQuery, page: PageRequest) -> Page[UserView]:
        context.require(Permission.USERS_READ)
        async with self._uow() as uow:
            result = await uow.users.page(query, page)
            roles = await uow.roles.role_keys_for_users([user.id for user in result.items])
        items = [UserView(user=user, roles=roles.get(user.id, frozenset())) for user in result.items]
        return Page(items=items, next_cursor=result.next_cursor)


class GetUser:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, user_id: UUID) -> UserDetails:
        context.require(Permission.USERS_READ)
        async with self._uow() as uow:
            return await _details(uow, await _load_user(uow, user_id))


@dataclass(frozen=True, slots=True)
class CreateUserCommand:
    email: str
    display_name: str
    roles: frozenset[str] = frozenset()
    send_invitation: bool = False  # the activation link goes out by email instead of in the response


class CreateUser:
    """Creates an ``invited`` user without a password and returns a one-time activation link (ADR-015), or
    queues an invitation with the link (ADR-028 §5)."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        links: ActivationLinks,
        mailer: AccountMailer | None = None,
    ) -> None:
        self._uow, self._clock, self._links, self._mailer = uow, clock, links, mailer

    async def execute(
        self, context: SecurityContext, client: ClientInfo, command: CreateUserCommand
    ) -> CreatedUser:
        context.require(Permission.USERS_MANAGE)
        if command.roles:
            context.require(Permission.ROLES_ASSIGN)
        email = validate_email(command.email, field="email")
        display_name = validate_display_name(command.display_name)
        invite = command.send_invitation
        if invite:
            if not self._links.enabled:
                raise PasswordLoginDisabledError()
            if self._mailer is None:
                raise MailNotConfiguredError()
            await self._mailer.require_configured()
        now = self._clock.now()
        async with self._uow() as uow:
            await validate_role_keys(uow, command.roles)
            if await uow.users.get_by_email(email) is not None:
                raise EmailTakenError("A user with this email already exists.")
            user = User(
                id=new_id(),
                email=email,
                display_name=display_name,
                password_hash=None,
                status=UserStatus.INVITED,
                created_at=now,
            )
            try:
                await uow.users.add(user)
            except UniqueViolationError:
                raise EmailTakenError("A user with this email already exists.") from None
            await uow.roles.set_user_roles(user.id, command.roles, granted_by=context.user_id)
            link = (
                await self._links.issue(uow, user.id, now=now, by=context.user_id)
                if self._links.enabled and not invite
                else None
            )
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USER_CREATED,
                    target_type="user",
                    target_id=user.id,
                    details={"roles": joined(command.roles), "status": user.status.value},
                )
            )
            await uow.commit()
        if invite and self._mailer is not None:
            await self._mailer.invite(user.id, by=context.user_id)
        return CreatedUser(
            details=UserDetails(user=user, roles=command.roles), activation=link, invitation_queued=invite
        )


@dataclass(frozen=True, slots=True)
class UpdateUserCommand:
    display_name: str | None = None
    status: UserStatus | None = None
    email: str | None = None


class UpdateUser:
    """Rename, change the email, disable or re-enable. Disabling revokes every session of the user at once.

    A new email deletes an unused password reset link: it was mailed to the old address. The activation link
    of an invited user stays (an administrator hands it over, it is not tied to the address), and so do
    sessions and identities linked through the identity provider (matched by issuer and subject, ADR-026).
    """

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock, mailer: AccountMailer | None = None) -> None:
        self._uow, self._clock, self._mailer = uow, clock, mailer

    async def execute(
        self, context: SecurityContext, client: ClientInfo, user_id: UUID, command: UpdateUserCommand
    ) -> UserDetails:
        context.require(Permission.USERS_MANAGE)
        if command.status is UserStatus.INVITED:
            raise InvalidInputError("status", "invalid_status", "status must be 'active' or 'disabled'.")
        display_name = (
            validate_display_name(command.display_name) if command.display_name is not None else None
        )
        email = validate_email(command.email, field="email") if command.email is not None else None
        if command.status is UserStatus.DISABLED and user_id == context.user_id:
            raise SelfModificationError("You cannot disable your own account.")
        now = self._clock.now()
        async with self._uow() as uow:
            if command.status is UserStatus.DISABLED:
                await uow.roles.lock_administrators()
            user = await _load_user(uow, user_id, for_update=True)
            changed: list[str] = []
            if display_name is not None and display_name != user.display_name:
                user.display_name = display_name
                changed.append("display_name")
            old_email: str | None = None
            if email is not None and email != user.email:
                if await uow.users.get_by_email(email) is not None:
                    raise EmailTakenError("A user with this email already exists.")
                old_email, user.email = user.email, email
                changed.append("email")
            status_action: AuditAction | None = None
            if command.status is UserStatus.DISABLED and user.status is not UserStatus.DISABLED:
                await _ensure_another_administrator(uow, user)
                user.status = UserStatus.DISABLED
                status_action = AuditAction.USER_DISABLED
            elif command.status is UserStatus.ACTIVE and user.status is not UserStatus.ACTIVE:
                if user.status is UserStatus.INVITED:
                    raise InvalidUserStateError(
                        "An invited user becomes active by using the activation link."
                    )
                # A never-activated account goes back to "invited", not to an active account without password.
                user.status = UserStatus.ACTIVE if user.password_hash is not None else UserStatus.INVITED
                changed.append("status")
            if not changed and status_action is None:
                return await _details(uow, user)
            try:
                await uow.users.update(user, at=now)
            except UniqueViolationError:
                raise EmailTakenError("A user with this email already exists.") from None
            if "email" in changed:
                await uow.password_resets.delete(user.id)
            details: dict[str, str | int | bool] = {}
            if status_action is AuditAction.USER_DISABLED:
                details["sessions_revoked"] = await uow.sessions.revoke_all_for_user(
                    user.id, reason=SessionRevokeReason.USER_DISABLED, at=now
                )
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.USER_DISABLED,
                        target_type="user",
                        target_id=user.id,
                        details=details,
                    )
                )
            if changed:
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.USER_UPDATED,
                        target_type="user",
                        target_id=user.id,
                        details={"fields": ",".join(changed), "status": user.status.value},
                    )
                )
            result = await _details(uow, user)
            await uow.commit()
        if old_email is not None and self._mailer is not None:
            # The address that no longer signs in learns about it (ADR-028 §5).
            await self._mailer.email_changed(user.id, old_email=old_email)
        return result


async def delete_user_in(
    uow: UnitOfWork, user: User, *, by: UUID | None, now: datetime
) -> tuple[int, SetChange[str]]:
    """Soft delete of a locked, live user inside the caller's transaction (after ``lock_administrators``):
    refused for the last active administrator. Shared by the API and ``maintenance reapply-deletions``
    (ADR-023 §6). Returns the number of revoked sessions and the removed roles."""
    await _ensure_another_administrator(uow, user)
    user.deleted_at = now
    await uow.users.update(user, at=now)
    revoked = await uow.sessions.revoke_all_for_user(user.id, reason=SessionRevokeReason.ADMIN, at=now)
    await uow.activations.delete(user.id)
    await uow.groups.remove_user_from_all(user.id)
    removed = await uow.roles.set_user_roles(user.id, frozenset(), granted_by=by)
    return revoked, removed


class DeleteUser:
    """Soft delete: sign-in impossible, sessions revoked, memberships and roles removed, email freed."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext, client: ClientInfo, user_id: UUID) -> None:
        context.require(Permission.USERS_MANAGE)
        if user_id == context.user_id:
            raise SelfModificationError("You cannot delete your own account.")
        now = self._clock.now()
        async with self._uow() as uow:
            await uow.roles.lock_administrators()
            user = await _load_user(uow, user_id, for_update=True)
            revoked, removed = await delete_user_in(uow, user, by=context.user_id, now=now)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USER_DELETED,
                    target_type="user",
                    target_id=user.id,
                    details={"sessions_revoked": revoked, "roles_removed": joined(removed.removed)},
                )
            )
            await uow.commit()


class SetUserRoles:
    """Replace the user's direct roles. Removing ``admin`` from the last active administrator is refused."""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(
        self, context: SecurityContext, client: ClientInfo, user_id: UUID, roles: frozenset[str]
    ) -> UserDetails:
        context.require(Permission.ROLES_ASSIGN)
        async with self._uow() as uow:
            await validate_role_keys(uow, roles)
            await uow.roles.lock_administrators()
            user = await _load_user(uow, user_id, for_update=True)
            if ADMIN not in roles:
                await _ensure_another_administrator(uow, user)
            change = await uow.roles.set_user_roles(user.id, roles, granted_by=context.user_id)
            for role in sorted(change.added):
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.ROLE_ASSIGNED,
                        target_type="user",
                        target_id=user.id,
                        details={"role": role},
                    )
                )
            for role in sorted(change.removed):
                await uow.audit.record(
                    by_user(
                        context,
                        client,
                        AuditAction.ROLE_REVOKED,
                        target_type="user",
                        target_id=user.id,
                        details={"role": role},
                    )
                )
            result = await _details(uow, user)
            await uow.commit()
        return result


class RevokeUserSessions:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(self, context: SecurityContext, client: ClientInfo, user_id: UUID) -> int:
        context.require(Permission.USERS_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            user = await _load_user(uow, user_id)
            revoked = await uow.sessions.revoke_all_for_user(
                user.id, reason=SessionRevokeReason.ADMIN, at=now
            )
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.AUTH_SESSION_REVOKED_BY_ADMIN,
                    target_type="user",
                    target_id=user.id,
                    details={"sessions_revoked": revoked},
                )
            )
            await uow.commit()
        return revoked


class ReissueActivation:
    """A new activation link for an ``invited`` user; the previous one stops working."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock, links: ActivationLinks) -> None:
        self._uow, self._clock, self._links = uow, clock, links

    async def execute(self, context: SecurityContext, client: ClientInfo, user_id: UUID) -> ActivationLink:
        context.require(Permission.USERS_MANAGE)
        if not self._links.enabled:
            raise PasswordLoginDisabledError()
        now = self._clock.now()
        async with self._uow() as uow:
            user = await _load_user(uow, user_id, for_update=True)
            if user.status is not UserStatus.INVITED:
                raise InvalidUserStateError("Only invited users have an activation link.")
            link = await self._links.issue(uow, user.id, now=now, by=context.user_id)
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USER_ACTIVATION_REISSUED,
                    target_type="user",
                    target_id=user.id,
                )
            )
            await uow.commit()
        return link


class SendInvitation:
    """``POST /users/{id}/invitation``: mail a new activation link to an ``invited`` user (ADR-028 §5). The
    worker issues the link; the previous one stops working."""

    def __init__(self, uow: UnitOfWorkFactory, links: ActivationLinks, mailer: AccountMailer | None) -> None:
        self._uow, self._links, self._mailer = uow, links, mailer

    async def execute(self, context: SecurityContext, client: ClientInfo, user_id: UUID) -> None:
        context.require(Permission.USERS_MANAGE)
        if not self._links.enabled:
            raise PasswordLoginDisabledError()
        if self._mailer is None:
            raise MailNotConfiguredError()
        await self._mailer.require_configured()
        async with self._uow() as uow:
            user = await _load_user(uow, user_id)
            if user.status is not UserStatus.INVITED:
                raise InvalidUserStateError("Only invited users have an activation link.")
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USER_ACTIVATION_REISSUED,
                    target_type="user",
                    target_id=user.id,
                    details={"by_email": True},
                )
            )
            await uow.commit()
        await self._mailer.invite(user.id, by=context.user_id)


IDENTITY_NOT_FOUND = "Identity not found."


class ListUserIdentities:
    """The identity provider's identities linked to a user (ADR-026 §4); the subject itself is not shown."""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def execute(self, context: SecurityContext, user_id: UUID) -> list[UserIdentity]:
        context.require(Permission.USERS_READ)
        async with self._uow() as uow:
            user = await _load_user(uow, user_id)
            return await uow.identities.list_for_user(user.id)


class UnlinkUserIdentity:
    """Removes the link and revokes the user's sessions established through the provider (ADR-026 §4).

    The next sign-in through the provider is a first sign-in again (verified email, allowed domain): unlinking
    corrects a wrong link, it does not block anyone. To block a user, disable them."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    async def execute(
        self, context: SecurityContext, client: ClientInfo, user_id: UUID, identity_id: UUID
    ) -> None:
        context.require(Permission.USERS_MANAGE)
        now = self._clock.now()
        async with self._uow() as uow:
            user = await _load_user(uow, user_id, for_update=True)
            identity = next(
                (item for item in await uow.identities.list_for_user(user.id) if item.id == identity_id), None
            )
            # Another user's identity is reported exactly like a missing one.
            if identity is None or not await uow.identities.delete(identity.id):
                raise NotFoundError(IDENTITY_NOT_FOUND)
            revoked = await uow.sessions.revoke_all_for_user(
                user.id, reason=SessionRevokeReason.IDENTITY_UNLINKED, at=now, auth_method=AuthMethod.OIDC
            )
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    AuditAction.USER_IDENTITY_UNLINKED,
                    target_type="user",
                    target_id=user.id,
                    details={
                        "issuer": identity.issuer,
                        "subject_sha256": hashlib.sha256(identity.subject.encode("utf-8")).hexdigest(),
                        "sessions_revoked": revoked,
                    },
                )
            )
            await uow.commit()

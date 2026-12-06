"""The administrator's password again before a sensitive change (ADR-028 §2, ADR-034 §2).

Login throttling applies; a wrong password is audited as ``denied`` under the action being attempted. An
account without a password (SSO only) cannot confirm here: the server configuration is its way.
"""

from __future__ import annotations

from plummy.application.audit import by_user
from plummy.application.auth.throttle import AttemptThrottle
from plummy.application.errors import AuthenticationRequiredError, InvalidInputError, PasswordNotSetError
from plummy.application.ports import PasswordHasher, UnitOfWorkFactory
from plummy.application.security import ClientInfo, SecurityContext
from plummy.domain.audit import AuditAction, AuditOutcome
from plummy.domain.identity import UserStatus


async def reauthenticate(
    uow_factory: UnitOfWorkFactory,
    hasher: PasswordHasher,
    throttle: AttemptThrottle,
    context: SecurityContext,
    client: ClientInfo,
    current_password: str,
    action: AuditAction,
) -> None:
    await throttle.before_login(ip_address=client.ip_address, email=context.email)
    async with uow_factory() as uow:
        user = await uow.users.get(context.user_id)
    if user is None or user.deleted_at is not None or user.status is not UserStatus.ACTIVE:
        raise AuthenticationRequiredError()
    if user.password_hash is None:
        raise PasswordNotSetError()
    if not await hasher.verify(user.password_hash, current_password):
        await throttle.login_failed(email=context.email)
        async with uow_factory() as uow:
            await uow.audit.record(
                by_user(
                    context,
                    client,
                    action,
                    target_type="user",
                    target_id=user.id,
                    details={"reason": "invalid_current_password"},
                    outcome=AuditOutcome.DENIED,
                )
            )
            await uow.commit()
        raise InvalidInputError(
            "current_password", "invalid_current_password", "The current password is incorrect."
        )

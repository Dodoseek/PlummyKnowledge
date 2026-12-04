"""Mail settings in the database on real PostgreSQL (ADR-028 §1, §2, §5): the password only in the vault, a
new server needs the password again, the server configuration wins, and the account messages of the worker.
The HTTP routes are covered by the setup and administration API tests."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from plummy.application.errors import InvalidInputError, MailNotConfiguredError, MailTestFailedError
from plummy.application.mail.dispatch import InvalidMailParamsError
from plummy.application.mail.settings import MailConfiguration, MailSettingsInput, store_mail_settings
from plummy.application.ports import MailDeliveryError, OutgoingMail, RelayConfig
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.users.mail import UserMailNotices
from plummy.application.users.use_cases import ActivationLinks
from plummy.composition import load_secret_cipher
from plummy.domain.mail import MailSecurity, MailSettingsSource
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.integration.harness import Harness

pytestmark = pytest.mark.integration

PASSWORD = "relay-password-for-tests"
PUBLIC_URL = "https://testserver"


@dataclass
class Relay:
    """``MailSenderFactory`` and ``MailSender`` in one: records what it was created with and what it sent."""

    configs: list[RelayConfig] = field(default_factory=list)
    sent: list[OutgoingMail] = field(default_factory=list)
    fail_with: MailDeliveryError | None = None

    def create(self, config: RelayConfig) -> Relay:
        self.configs.append(config)
        return self

    async def send(self, mail: OutgoingMail) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(mail)


@dataclass
class Env:
    harness: Harness
    uow: SqlAlchemyUnitOfWorkFactory
    vault: SecretVault
    relay: Relay

    def mail(
        self, *, server: RelayConfig | None = None, public_url: str | None = PUBLIC_URL
    ) -> MailConfiguration:
        return MailConfiguration(self.uow, self.vault, self.relay, server=server, public_url=public_url)

    async def store(self, **overrides: object) -> None:
        values: dict[str, object] = {
            "host": "smtp.example.com",
            "security": MailSecurity.STARTTLS,
            "sender": "KB <kb@example.com>",
            "username": "kb@example.com",
            "password": PASSWORD,
            "provider": "custom",
        }
        values.update(overrides)
        async with self.uow() as uow:
            await store_mail_settings(
                uow,
                self.vault,
                MailSettingsInput(**values),  # type: ignore[arg-type]
                now=SystemClock().now(),
                by=None,
            )
            await uow.commit()


@pytest.fixture
async def env(harness: Harness) -> Env:
    uow = SqlAlchemyUnitOfWorkFactory(harness.resources.session_factory)
    vault = SecretVault(load_secret_cipher(harness.settings), SystemClock())
    return Env(harness, uow, vault, Relay())


# --- settings -------------------------------------------------------------------------------------------


async def test_settings_are_stored_with_the_password_in_the_vault(env: Env) -> None:
    mail = env.mail()
    assert not await mail.configured()
    assert (await mail.view()).source is None

    await env.store()

    assert await mail.configured()
    view = await mail.view()
    assert (view.source, view.host, view.port, view.security, view.password_configured) == (
        MailSettingsSource.DATABASE,
        "smtp.example.com",
        587,
        MailSecurity.STARTTLS,
        True,
    )
    assert view.verified_at is None
    relay = await mail.relay()
    assert relay is not None
    assert relay.password is not None
    assert relay.password.reveal() == PASSWORD
    # Only ciphertext in the database.
    rows = await env.harness.sql("SELECT kind, ciphertext FROM secret_references")
    assert [row[0] for row in rows] == ["smtp_password"]
    assert PASSWORD.encode() not in bytes(rows[0][1])
    assert PASSWORD not in str(await env.harness.sql("SELECT * FROM mail_settings"))


async def test_a_new_server_or_account_needs_the_password_again(env: Env) -> None:
    await env.store()
    for change in (
        {"host": "evil.example.net"},
        {"port": 2525},
        {"security": MailSecurity.TLS},
        {"username": "x"},
    ):
        with pytest.raises(InvalidInputError) as caught:
            await env.store(password=None, **change)
        assert caught.value.error_code == "password_required"
    # The sender or the preset may change without it; the secret is reused.
    await env.store(password=None, sender="kb2@example.com", provider="gmail")
    assert len(await env.harness.sql("SELECT id FROM secret_references")) == 1
    view = await env.mail().view()
    assert (view.sender, view.provider, view.password_configured) == ("kb2@example.com", "gmail", True)


async def test_the_first_settings_with_an_account_need_a_password(env: Env) -> None:
    with pytest.raises(InvalidInputError) as caught:
        await env.store(password=None)
    assert caught.value.error_code == "password_required"
    assert await env.harness.sql("SELECT count(*) FROM mail_settings") == [(0,)]


async def test_a_new_password_replaces_the_secret_and_no_account_deletes_it(env: Env) -> None:
    await env.store()
    await env.store(password="another-relay-password")
    relay = await env.mail().relay()
    assert relay is not None
    assert relay.password is not None
    assert relay.password.reveal() == "another-relay-password"
    assert len(await env.harness.sql("SELECT id FROM secret_references")) == 1

    await env.store(username=None, password=None)
    assert await env.harness.sql("SELECT count(*) FROM secret_references") == [(0,)]
    relay = await env.mail().relay()
    assert relay is not None
    assert (relay.username, relay.password) == (None, None)


async def test_the_server_configuration_wins_and_reads_nothing(env: Env) -> None:
    await env.store()
    server = RelayConfig(
        MailSettingsSource.SERVER, "relay.internal", 465, MailSecurity.TLS, "kb@corp.example"
    )
    mail = env.mail(server=server)
    assert mail.managed_by_server
    assert await mail.relay() is server
    assert (await mail.view()).source is MailSettingsSource.SERVER


async def test_without_public_url_mail_is_not_configured(env: Env) -> None:
    await env.store()
    mail = env.mail(public_url=None)
    assert not await mail.configured()
    assert await mail.sender() is None


async def test_send_test_reports_the_relay_verdict(env: Env) -> None:
    mail = env.mail()
    with pytest.raises(MailNotConfiguredError):
        await mail.send_test(to="me@example.com", organization=None)
    await env.store()
    await mail.send_test(to="me@example.com", organization="Acme")
    assert [m.to for m in env.relay.sent] == ["me@example.com"]

    env.relay.fail_with = MailDeliveryError("auth_failed", transient=False, smtp_code=535)
    with pytest.raises(MailTestFailedError) as caught:
        await mail.send_test(to="me@example.com", organization=None)
    assert (caught.value.reason, caught.value.smtp_code) == ("auth_failed", 535)


async def test_mark_verified_only_for_the_tested_settings(env: Env) -> None:
    await env.store()
    async with env.uow() as uow:
        before = await uow.mail_settings.get()
    assert before is not None
    await env.store(password=None, sender="kb2@example.com")  # changed while the test message was out
    async with env.uow() as uow:
        assert not await uow.mail_settings.mark_verified(at=SystemClock().now(), updated_at=before.updated_at)
        current = await uow.mail_settings.get()
        assert current is not None
        assert await uow.mail_settings.mark_verified(at=SystemClock().now(), updated_at=current.updated_at)
        await uow.commit()
    assert (await env.mail().view()).verified_at is not None
    await env.store(password=None, sender="kb3@example.com")
    assert (await env.mail().view()).verified_at is None  # every change clears it


# --- account messages of the worker -------------------------------------------------------------------


def _notices(env: Env, *, sender: Relay | None = None, enabled: bool = True) -> UserMailNotices:
    return UserMailNotices(
        env.uow,
        SystemClock(),
        sender if sender is not None else env.relay,
        ActivationLinks(PUBLIC_URL, enabled=enabled),
        public_url=PUBLIC_URL,
    )


async def _invited(env: Env, email: str = "new@example.com") -> tuple[str, str]:
    """An administrator and a user they invited (no password yet)."""
    admin = await env.harness.create_user("admin@example.com", "admin password 12", "admin")
    user = await env.harness.create_user(email, "unused password 12", None)
    await env.harness.sql(
        "UPDATE users SET status = 'invited', password_hash = NULL, password_changed_at = NULL "
        "WHERE id = CAST(:id AS uuid)",
        id=user,
    )
    return admin, user


async def test_invitation_issues_a_fresh_link_in_the_worker(env: Env) -> None:
    admin, user = await _invited(env)
    async with env.uow() as uow:
        await uow.application_settings.set_organization_name("Acme", at=SystemClock().now(), by=None)
        await uow.commit()
    notices = _notices(env)
    params = {"user_id": user, "by": admin}

    assert await notices.invitation(params, 1) == "sent"
    assert await notices.invitation(params, 1) == "sent"
    first, second = env.relay.sent
    assert first.to == "new@example.com"
    assert "https://testserver/activate#token=" in first.text
    assert "Acme" in first.text
    assert first.text != second.text
    # One live token: the second message replaced the first link.
    assert (
        len(
            await env.harness.sql(
                "SELECT 1 FROM user_activation_tokens WHERE user_id = CAST(:id AS uuid)", id=user
            )
        )
        == 1
    )
    audit = await env.harness.sql(
        "SELECT outcome, details->>'template' FROM audit_logs WHERE action = 'mail.sent'"
    )
    assert audit == [("success", "invitation"), ("success", "invitation")]
    # No token or address in the audit log.
    assert "token=" not in str(await env.harness.sql("SELECT details FROM audit_logs"))


async def test_invitation_is_in_the_inviters_language_until_the_user_has_one(env: Env) -> None:
    admin, user = await _invited(env)
    await env.harness.sql("UPDATE users SET locale = 'ru' WHERE id = CAST(:id AS uuid)", id=admin)
    params = {"user_id": user, "by": admin}

    assert await _notices(env).invitation(params, 1) == "sent"
    await env.harness.sql("UPDATE users SET locale = 'en' WHERE id = CAST(:id AS uuid)", id=user)
    assert await _notices(env).invitation(params, 1) == "sent"
    first, second = env.relay.sent
    assert first.subject == "Приглашение в PlummyKnowledge"
    assert "Откройте ссылку" in first.text
    assert second.subject == "You are invited to PlummyKnowledge"


async def test_email_changed_is_in_the_users_language(env: Env) -> None:
    _, user = await _invited(env)
    await env.harness.sql("UPDATE users SET locale = 'ru' WHERE id = CAST(:id AS uuid)", id=user)
    assert await _notices(env).email_changed({"user_id": user, "old_email": "old@example.com"}, 1) == "sent"
    (mail,) = env.relay.sent
    assert mail.subject == "Адрес входа в PlummyKnowledge изменён"


async def test_invitation_skips_an_activated_user_and_refuses_bad_params(env: Env) -> None:
    admin, user = await _invited(env)
    await env.harness.sql("UPDATE users SET status = 'active' WHERE id = CAST(:id AS uuid)", id=user)
    assert await _notices(env).invitation({"user_id": user, "by": admin}, 1) == "skipped"
    assert await _notices(env, enabled=False).invitation({"user_id": user, "by": admin}, 1) == "disabled"
    with pytest.raises(InvalidMailParamsError):
        await _notices(env).invitation({"user_id": "not-a-uuid", "by": admin}, 1)
    with pytest.raises(InvalidMailParamsError):
        await _notices(env).invitation({"user_id": user}, 1)
    assert env.relay.sent == []


async def test_a_failed_invitation_is_audited_and_raised_for_a_retry(env: Env) -> None:
    admin, user = await _invited(env)
    env.relay.fail_with = MailDeliveryError("connection_failed", transient=True)
    with pytest.raises(MailDeliveryError):
        await _notices(env).invitation({"user_id": user, "by": admin}, 2)
    audit = await env.harness.sql("SELECT outcome, details FROM audit_logs WHERE action = 'mail.failed'")
    assert [(row[0], row[1]["reason"], row[1]["attempt"]) for row in audit] == [
        ("failure", "connection_failed", 2)
    ]


async def test_email_changed_goes_to_the_old_address_without_a_link(env: Env) -> None:
    _, user = await _invited(env)
    assert await _notices(env).email_changed({"user_id": user, "old_email": "old@example.com"}, 1) == "sent"
    (mail,) = env.relay.sent
    assert mail.to == "old@example.com"
    assert "#token=" not in mail.text
    await env.harness.sql("UPDATE users SET deleted_at = now() WHERE id = CAST(:id AS uuid)", id=user)
    assert (
        await _notices(env).email_changed({"user_id": user, "old_email": "old@example.com"}, 1) == "skipped"
    )


async def test_notices_without_a_relay_are_disabled(env: Env) -> None:
    admin, user = await _invited(env)
    notices = UserMailNotices(
        env.uow, SystemClock(), None, ActivationLinks(PUBLIC_URL), public_url=PUBLIC_URL
    )
    assert await notices.invitation({"user_id": user, "by": admin}, 1) == "disabled"
    assert await notices.email_changed({"user_id": user, "old_email": "o@example.com"}, 1) == "disabled"

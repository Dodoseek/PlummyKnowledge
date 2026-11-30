"""Sign-in through the identity provider (ADR-026 §2, §4, §7): the start and callback use cases on real
PostgreSQL and Redis, the real ``OidcClient`` through ``SafeHttpClient`` and the network policy, and a fake
provider on loopback that signs real ID tokens (``tests.fake_oidc``).

The routes come in step 14.4; here the use cases are driven as the routes will drive them."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from plummy.application.auth.oidc import (
    CompleteSignIn,
    SignInCallback,
    SignInResult,
    StartedSignIn,
    StartSignIn,
)
from plummy.application.errors import NotFoundError, RateLimitedError
from plummy.application.security import ClientInfo
from tests.fake_http import serve
from tests.fake_oidc import CLIENT_ID, CLIENT_SECRET, FakeOidc, identity_config
from tests.integration.harness import ADMIN_EMAIL, Harness, running_auth_app
from tests.integration.rbac import invite, login, setup_admin_client, token_from

pytestmark = pytest.mark.integration

CLIENT = ClientInfo(ip_address="203.0.113.7", user_agent="pytest-browser")
EMAIL = "ada@example.com"


@dataclass
class Env:
    harness: Harness
    fake: FakeOidc

    @property
    def start(self) -> StartSignIn:
        return self.harness.resources.auth.oidc_start

    @property
    def callback(self) -> CompleteSignIn:
        return self.harness.resources.auth.oidc_callback

    async def begin(self, return_to: str | None = None) -> tuple[StartedSignIn, str]:
        started = await self.start.execute(CLIENT, return_to=return_to)
        query = parse_qs(urlsplit(started.redirect).query)
        return started, query["state"][0]

    async def sign_in(
        self,
        *,
        return_to: str | None = None,
        previous_token: str | None = None,
        **claims: Any,
    ) -> SignInResult:
        """The whole browser round trip: start, sign in at the provider, come back with the code."""
        started, state = await self.begin(return_to)
        code = self.fake.authorize(started.redirect, **claims)
        return await self.callback.execute(
            SignInCallback(
                state=state,
                code=code,
                error=None,
                binding=started.binding,
                client=CLIENT,
                previous_token=previous_token,
            )
        )


OidcApp = Callable[..., AbstractAsyncContextManager[Env]]


@pytest.fixture
def oidc_app(migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path) -> OidcApp:
    @asynccontextmanager
    async def start(**overrides: Any) -> AsyncIterator[Env]:
        fake = FakeOidc()
        async with serve(fake.handle) as server:
            fake.port = server.port
            config = tmp_path / "plummy.toml"
            config.write_text(identity_config(server.port))
            settings: dict[str, Any] = {
                "config_file": config,
                "oidc_issuer": fake.issuer,
                "oidc_client_id": CLIENT_ID,
                "oidc_client_secret": CLIENT_SECRET,
                **overrides,
            }
            async with running_auth_app(
                migrated_database_url, redis_url, tmp_path / "bootstrap", **settings
            ) as harness:
                await setup_admin_client(harness)
                yield Env(harness=harness, fake=fake)

    return start


@pytest.fixture
async def env(oidc_app: OidcApp) -> AsyncIterator[Env]:
    async with oidc_app() as running:
        yield running


def _error(result: SignInResult) -> str:
    assert result.session is None
    path = urlsplit(result.redirect)
    assert path.path == "/login", result.redirect
    return parse_qs(path.query)["error"][0]


async def _invited(env: Env, email: str = EMAIL) -> str:
    created = await invite(env.harness.client, email, display_name="Ada", roles=["member"])
    return str(created["user"]["id"])


async def _audit(env: Env, action: str) -> list[tuple[str, dict[str, Any]]]:
    rows = await env.harness.sql(
        "SELECT outcome, details FROM audit_logs WHERE action = :action ORDER BY created_at, id",
        action=action,
    )
    return [(row[0], row[1]) for row in rows]


async def _identities(env: Env) -> list[Any]:
    return await env.harness.sql(
        "SELECT user_id::text, issuer, subject, email, last_login_at FROM user_identities ORDER BY created_at"
    )


# --- link_only: the first sign-in links a user the administrator created ------------------------------


async def test_first_sign_in_activates_an_invited_user_without_a_password(env: Env) -> None:
    user_id = await _invited(env)
    result = await env.sign_in(sub="ada-1", email=EMAIL, return_to="/chat")

    assert result.redirect == "/chat"
    assert result.session is not None
    context = await env.harness.resources.auth.authenticate.execute(result.session.token)
    assert str(context.user_id) == user_id

    [(status, password_hash, last_login)] = await env.harness.sql(
        "SELECT status, password_hash, last_login_at FROM users WHERE id = CAST(:id AS uuid)", id=user_id
    )
    assert (status, password_hash) == ("active", None)
    assert last_login is not None
    # The activation link is void: the provider replaced it.
    assert (
        await env.harness.sql(
            "SELECT 1 FROM user_activation_tokens WHERE user_id = CAST(:id AS uuid)", id=user_id
        )
        == []
    )
    [(linked_user, issuer, subject, email, _)] = await _identities(env)
    assert (linked_user, issuer, subject, email) == (user_id, env.fake.issuer, "ada-1", EMAIL)
    [(method,)] = await env.harness.sql(
        "SELECT auth_method FROM sessions WHERE id = CAST(:id AS uuid)",
        id=str(result.session.context.session_id),
    )
    assert method == "oidc"

    [(_, activated)] = await _audit(env, "user.activated")
    assert activated == {"method": "oidc"}
    [(_, linked)] = await _audit(env, "user.identity.linked")
    assert linked["issuer"] == env.fake.issuer
    assert linked["email_domain"] == "example.com"
    assert "ada-1" not in str(linked)
    assert EMAIL not in str(linked)
    succeeded = await _audit(env, "auth.login.succeeded")
    assert succeeded[-1] == ("success", {"method": "oidc"})


async def test_a_user_with_a_password_is_linked_and_keeps_password_sign_in(env: Env) -> None:
    result = await env.sign_in(sub="admin-1", email=ADMIN_EMAIL)
    assert result.session is not None
    [(_, _, subject, _, _)] = await _identities(env)
    assert subject == "admin-1"
    async with env.harness.new_client() as browser:
        assert (await login(browser, ADMIN_EMAIL)).status_code == 200


async def test_later_sign_ins_match_the_subject_even_after_an_email_change(env: Env) -> None:
    user_id = await _invited(env)
    assert (await env.sign_in(sub="ada-1", email=EMAIL)).session is not None

    # The provider now reports another (even unverified) email: the subject still decides.
    again = await env.sign_in(sub="ada-1", email="ada.lovelace@example.com", email_verified=False)
    assert again.session is not None
    assert str(again.session.context.user_id) == user_id
    [(_, _, _, email, last_login)] = await _identities(env)
    assert email == "ada.lovelace@example.com"
    assert last_login is not None
    assert len(await _audit(env, "user.identity.linked")) == 1


async def test_another_subject_with_a_linked_users_email_is_not_linked(env: Env) -> None:
    await _invited(env)
    assert (await env.sign_in(sub="ada-1", email=EMAIL)).session is not None
    # A reused or reassigned email at the provider must not open the account.
    assert _error(await env.sign_in(sub="mallory", email=EMAIL)) == "oidc_not_linked"
    assert len(await _identities(env)) == 1
    [(_, details)] = await _audit(env, "auth.login.failed")
    assert details["reason"] == "linked_to_another_subject"
    assert details["method"] == "oidc"


async def test_no_user_with_the_email_is_not_linked_in_link_only_mode(env: Env) -> None:
    assert _error(await env.sign_in(sub="stranger", email="stranger@example.com")) == "oidc_not_linked"
    assert await _identities(env) == []
    assert await env.harness.sql("SELECT 1 FROM users WHERE email = 'stranger@example.com'") == []


async def test_an_unverified_or_missing_email_is_refused_on_the_first_sign_in(env: Env) -> None:
    await _invited(env)
    assert _error(await env.sign_in(sub="ada-1", email=EMAIL, email_verified=False)) == (
        "oidc_email_unverified"
    )
    assert _error(await env.sign_in(sub="ada-1", email=None)) == "oidc_email_unverified"
    assert await _identities(env) == []
    [(status,)] = await env.harness.sql("SELECT status FROM users WHERE email = :email", email=EMAIL)
    assert status == "invited"


async def test_an_email_outside_the_allowed_domains_is_not_linked(oidc_app: OidcApp) -> None:
    async with oidc_app(oidc_allowed_email_domains=["corp.example.com"]) as env:
        await _invited(env)
        assert _error(await env.sign_in(sub="ada-1", email=EMAIL)) == "oidc_not_linked"
        # A lookalike domain is not a subdomain match.
        assert _error(await env.sign_in(sub="ada-1", email="ada@evilcorp.example.com")) == "oidc_not_linked"
        await _invited(env, "ada@corp.example.com")
        assert (await env.sign_in(sub="ada-1", email="ada@corp.example.com")).session is not None


async def test_a_disabled_user_signs_in_neither_first_nor_later(env: Env) -> None:
    user_id = await _invited(env)
    assert (await env.sign_in(sub="ada-1", email=EMAIL)).session is not None
    other_id = await _invited(env, "grace@example.com")
    admin = env.harness.client
    for target in (user_id, other_id):
        response = await admin.patch(f"/api/v1/users/{target}", json={"status": "disabled"})
        assert response.status_code == 200, response.text

    assert _error(await env.sign_in(sub="ada-1", email=EMAIL)) == "oidc_user_disabled"
    assert _error(await env.sign_in(sub="grace-1", email="grace@example.com")) == "oidc_user_disabled"
    assert len(await _identities(env)) == 1


async def test_a_deleted_users_identity_no_longer_signs_in(env: Env) -> None:
    user_id = await _invited(env)
    assert (await env.sign_in(sub="ada-1", email=EMAIL)).session is not None
    response = await env.harness.client.delete(f"/api/v1/users/{user_id}")
    assert response.status_code == 204, response.text
    assert _error(await env.sign_in(sub="ada-1", email=EMAIL)) == "oidc_user_disabled"


async def test_the_session_of_the_browser_is_superseded(env: Env) -> None:
    await _invited(env)
    first = await env.sign_in(sub="ada-1", email=EMAIL)
    assert first.session is not None
    second = await env.sign_in(sub="ada-1", email=EMAIL, previous_token=first.session.token)
    assert second.session is not None
    [(reason,)] = await env.harness.sql(
        "SELECT revoke_reason FROM sessions WHERE id = CAST(:id AS uuid)",
        id=str(first.session.context.session_id),
    )
    assert reason == "superseded"


# --- auto: a user is created --------------------------------------------------------------------------


async def test_auto_provisioning_creates_a_member_without_a_password(oidc_app: OidcApp) -> None:
    async with oidc_app(oidc_provisioning="auto", oidc_allowed_email_domains=["example.com"]) as env:
        result = await env.sign_in(sub="new-1", email="New.Person@Example.com", name="  New Person  ")
        assert result.session is not None
        [(user_id, email, name, status, password_hash)] = await env.harness.sql(
            "SELECT id::text, email, display_name, status, password_hash FROM users WHERE email = :email",
            email="new.person@example.com",
        )
        assert (email, name, status) == ("new.person@example.com", "New Person", "active")
        assert password_hash is None
        assert result.session.context.roles == frozenset({"member"})
        assert (
            await env.harness.sql(
                "SELECT 1 FROM knowledge_base_access WHERE user_id = CAST(:id AS uuid)", id=user_id
            )
            == []
        )
        [(_, created)] = [row for row in await _audit(env, "user.created") if row[1].get("source") == "oidc"]
        assert created == {"source": "oidc", "roles": "member", "status": "active"}

        # No name: the email stands in; a foreign domain is still refused.
        nameless = await env.sign_in(sub="new-2", email="nameless@example.com", name=None)
        assert nameless.session is not None
        assert nameless.session.context.display_name == "nameless@example.com"
        assert _error(await env.sign_in(sub="x-1", email="x@other.example")) == "oidc_not_linked"


async def test_an_oidc_only_user_cannot_sign_in_with_a_password(oidc_app: OidcApp) -> None:
    async with oidc_app(oidc_provisioning="auto", oidc_allowed_email_domains=["example.com"]) as env:
        assert (await env.sign_in(sub="new-1", email="new@example.com")).session is not None
        async with env.harness.new_client() as browser:
            assert (await login(browser, "new@example.com", "")).status_code in {401, 422}
            assert (await login(browser, "new@example.com", "any long password at all")).status_code == 401


# --- the browser leg: state, binding cookie, provider errors ----------------------------------------


async def test_a_state_works_once(env: Env) -> None:
    await _invited(env)
    started, state = await env.begin()
    code = env.fake.authorize(started.redirect, sub="ada-1", email=EMAIL)
    callback = SignInCallback(state=state, code=code, error=None, binding=started.binding, client=CLIENT)
    assert (await env.callback.execute(callback)).session is not None
    assert _error(await env.callback.execute(callback)) == "oidc_failed"
    reasons = [details["reason"] for _, details in await _audit(env, "auth.login.failed")]
    assert reasons == ["state_invalid"]


@pytest.mark.parametrize("binding", [None, "", "x" * 43, "not a cookie value!"])
async def test_a_callback_without_the_binding_cookie_is_refused(env: Env, binding: str | None) -> None:
    """Login CSRF: a code brought into another browser does not sign that browser in."""
    await _invited(env)
    started, state = await env.begin()
    code = env.fake.authorize(started.redirect, sub="ada-1", email=EMAIL)
    refused = await env.callback.execute(
        SignInCallback(state=state, code=code, error=None, binding=binding, client=CLIENT)
    )
    assert _error(refused) == "oidc_failed"
    # The state is spent: the right browser cannot use it afterwards either.
    retry = await env.callback.execute(
        SignInCallback(state=state, code=code, error=None, binding=started.binding, client=CLIENT)
    )
    assert _error(retry) == "oidc_failed"
    assert await _identities(env) == []
    reasons = [details["reason"] for _, details in await _audit(env, "auth.login.failed")]
    assert reasons == ["binding_mismatch", "state_invalid"]


async def test_another_browsers_binding_cookie_is_refused(env: Env) -> None:
    await _invited(env)
    mine, my_state = await env.begin()
    theirs, _ = await env.begin()
    code = env.fake.authorize(mine.redirect, sub="ada-1", email=EMAIL)
    refused = await env.callback.execute(
        SignInCallback(state=my_state, code=code, error=None, binding=theirs.binding, client=CLIENT)
    )
    assert _error(refused) == "oidc_failed"


@pytest.mark.parametrize("state", [None, "", "short", "a" * 200, "bad state value with spaces"])
async def test_a_malformed_or_unknown_state_is_refused(env: Env, state: str | None) -> None:
    started, _ = await env.begin()
    refused = await env.callback.execute(
        SignInCallback(state=state, code="code", error=None, binding=started.binding, client=CLIENT)
    )
    assert _error(refused) == "oidc_failed"


async def test_a_refusal_at_the_provider_is_reported_and_other_errors_are_generic(env: Env) -> None:
    started, state = await env.begin()
    denied = await env.callback.execute(
        SignInCallback(state=state, code=None, error="access_denied", binding=started.binding, client=CLIENT)
    )
    assert _error(denied) == "oidc_denied"
    started, state = await env.begin()
    other = await env.callback.execute(
        SignInCallback(
            state=state, code=None, error="temporarily_unavailable", binding=started.binding, client=CLIENT
        )
    )
    assert _error(other) == "oidc_failed"
    started, state = await env.begin()
    missing = await env.callback.execute(
        SignInCallback(state=state, code=None, error=None, binding=started.binding, client=CLIENT)
    )
    assert _error(missing) == "oidc_failed"


async def test_a_code_the_provider_rejects_is_refused(env: Env) -> None:
    await _invited(env)
    started, state = await env.begin()
    refused = await env.callback.execute(
        SignInCallback(state=state, code="forged-code", error=None, binding=started.binding, client=CLIENT)
    )
    assert _error(refused) == "oidc_failed"
    [(_, details)] = await _audit(env, "auth.login.failed")
    assert details["reason"] == "code_rejected"


async def test_an_id_token_for_another_nonce_is_refused(env: Env) -> None:
    """The provider signs a token for another sign-in (or a replayed one): the nonce does not match."""
    await _invited(env)
    started, state = await env.begin()
    code = env.fake.authorize(started.redirect, sub="ada-1", email=EMAIL)
    env.fake.grants[code].claims["nonce"] = "nonce-of-another-sign-in"
    refused = await env.callback.execute(
        SignInCallback(state=state, code=code, error=None, binding=started.binding, client=CLIENT)
    )
    assert _error(refused) == "oidc_failed"
    [(_, details)] = await _audit(env, "auth.login.failed")
    assert details["reason"] == "token_invalid"
    assert await _identities(env) == []


async def test_return_to_accepts_application_paths_only(env: Env) -> None:
    await _invited(env)
    for return_to, expected in [
        ("/knowledge-bases", "/knowledge-bases"),
        ("https://evil.example/", "/"),
        ("//evil.example", "/"),
        ("/chat?x=1", "/"),
        (None, "/"),
    ]:
        result = await env.sign_in(sub="ada-1", email=EMAIL, return_to=return_to)
        assert result.redirect == expected


async def test_the_start_keeps_nothing_usable_in_redis(env: Env) -> None:
    """The record is stored under the hash of ``state`` and holds a hash of the binding cookie only."""
    from redis.asyncio import Redis

    started, state = await env.begin()
    assert started.binding is not None
    client = Redis.from_url(env.harness.settings.redis_url.get_secret_value(), decode_responses=True)
    try:
        keys = [key async for key in client.scan_iter(match="plummy:oidc:state:*")]
        values = [await client.get(key) for key in keys]
        ttls = [await client.ttl(key) for key in keys]
    finally:
        await client.aclose()
    assert keys
    assert all(state not in key for key in keys)
    assert all(value is not None and started.binding not in value for value in values)
    assert all(0 < ttl <= 600 for ttl in ttls)


async def test_the_start_is_rate_limited_per_address(env: Env) -> None:
    for _ in range(30):
        await env.start.execute(CLIENT, return_to=None)
    with pytest.raises(RateLimitedError):
        await env.start.execute(CLIENT, return_to=None)
    # Another address is not affected.
    await env.start.execute(ClientInfo(ip_address="198.51.100.9"), return_to=None)


async def test_without_an_identity_provider_both_steps_are_not_found(harness: Harness) -> None:
    with pytest.raises(NotFoundError):
        await harness.resources.auth.oidc_start.execute(CLIENT, return_to=None)
    with pytest.raises(NotFoundError):
        await harness.resources.auth.oidc_callback.execute(
            SignInCallback(state="s" * 43, code="c", error=None, binding="b" * 43, client=CLIENT)
        )


async def test_an_unreachable_provider_sends_the_browser_back_to_the_login_page(oidc_app: OidcApp) -> None:
    async with oidc_app() as env:
        env.fake.discovery_overrides["issuer"] = "https://another.example/realms/acme"
        started = await env.start.execute(CLIENT, return_to=None)
        assert started.binding is None
        assert _error(SignInResult(redirect=started.redirect, session=None)) == "oidc_failed"


async def test_audit_never_holds_codes_tokens_or_claims(env: Env) -> None:
    await _invited(env)
    started, state = await env.begin()
    code = env.fake.authorize(started.redirect, sub="secret-subject-42", email=EMAIL, name="Ada Secret")
    result = await env.callback.execute(
        SignInCallback(state=state, code=code, error=None, binding=started.binding, client=CLIENT)
    )
    assert result.session is not None
    await env.callback.execute(
        SignInCallback(state=state, code=code, error=None, binding=started.binding, client=CLIENT)
    )
    dump = str(await env.harness.sql("SELECT action, details FROM audit_logs"))
    secrets = (code, state, started.binding, "secret-subject-42", "Ada Secret", EMAIL, result.session.token)
    for value in secrets:
        assert value not in dump


async def test_an_invited_user_can_still_activate_by_link_when_not_signed_in_through_the_provider(
    env: Env,
) -> None:
    """Linking happens only on a sign-in: until then the administrator's link keeps working."""
    created = await invite(env.harness.client, EMAIL, display_name="Ada")
    async with env.harness.new_client() as browser:
        response = await browser.post(
            "/api/v1/auth/activate",
            json={"token": token_from(created["activation"]["url"]), "password": "a long enough password 1"},
        )
        assert response.status_code == 200, response.text
    # And the now active user with a password links on the first sign-in.
    assert (await env.sign_in(sub="ada-1", email=EMAIL)).session is not None

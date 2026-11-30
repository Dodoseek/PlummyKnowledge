"""The OpenID Connect client of the sign-in (ADR-026 §1-§3): Instance Settings, discovery, the code exchange
and ID token verification against a fake provider on loopback, hostile tokens included."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from plummy.application.ports import (
    IdentityClaims,
    IdentityExchangeRejectedError,
    IdentityProviderUnavailableError,
    IdentityTokenInvalidError,
)
from plummy.application.sources.oauth import code_challenge, new_code_verifier, new_state
from plummy.composition import identity_provider
from plummy.core.config import ConfigurationError, OidcProvisioning, load_settings
from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.identity.oidc import OidcClient
from tests.fake_http import Reply, serve
from tests.fake_oidc import CLIENT_ID, CLIENT_SECRET, REDIRECT, FakeOidc, b64url, identity_config

ISSUER = "https://id.example.test/realms/acme"

# --- Instance Settings ----------------------------------------------------------------------------------


def _load(**values: Any) -> Any:
    return load_settings(
        database_url="postgresql+asyncpg://u:p@db/plummy",
        redis_url="redis://redis:6379/0",
        **{"app_env": "test", **values},
    )


def _oidc(**values: Any) -> dict[str, Any]:
    return {
        "oidc_issuer": ISSUER,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": CLIENT_SECRET,
        "public_url": "https://plummy.example",
        **values,
    }


@pytest.mark.parametrize(
    "values",
    [
        {"oidc_issuer": ISSUER},
        {"oidc_issuer": ISSUER, "oidc_client_id": CLIENT_ID},
        {"oidc_client_id": CLIENT_ID, "oidc_client_secret": CLIENT_SECRET},
    ],
)
def test_issuer_client_id_and_secret_come_together(values: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError, match="must be set together"):
        _load(**values)


def test_configured_needs_public_url_and_gives_the_exact_redirect_uri() -> None:
    settings = _load(**_oidc())
    assert settings.oidc_configured
    assert settings.oidc_redirect_uri == REDIRECT
    assert settings.oidc_provisioning is OidcProvisioning.LINK_ONLY
    assert settings.oidc_scopes == ["openid", "email", "profile"]
    assert settings.password_login_enabled is True
    assert not _load(**_oidc(public_url=None)).oidc_configured
    assert not _load().oidc_configured


def test_the_secret_never_shows_and_may_come_from_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "oidc_client_secret"
    secret.write_text(CLIENT_SECRET + "\n")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_FILE", str(secret))
    settings = _load(oidc_issuer=ISSUER, oidc_client_id=CLIENT_ID, public_url="https://plummy.example")
    assert settings.oidc_client_secret is not None
    assert settings.oidc_client_secret.get_secret_value() == CLIENT_SECRET
    assert CLIENT_SECRET not in repr(settings)
    assert CLIENT_SECRET not in str(settings.safe_summary())
    assert settings.safe_summary()["oidc_configured"] is True


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"oidc_issuer": "id.example.test"}, "absolute http"),
        ({"oidc_issuer": "ftp://id.example.test"}, "absolute http"),
        ({"oidc_issuer": "https://id.example.test/?tenant=a"}, "query"),
        ({"oidc_issuer": "https://user:pw@id.example.test"}, "credentials"),
        ({"oidc_scopes": "email profile"}, "must include openid"),
        ({"oidc_scopes": 'openid "x'}, "invalid scope"),
        ({"oidc_allowed_email_domains": "example.test,not a domain"}, "domain names"),
        ({"oidc_provisioning": "auto"}, "requires OIDC_ALLOWED_EMAIL_DOMAINS"),
        ({"oidc_display_name": "Acme\nSSO"}, "printable"),
        ({"oidc_provisioning": "everyone"}, "OIDC_PROVISIONING"),
    ],
)
def test_invalid_oidc_settings(values: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        _load(**_oidc(**values))


def test_lists_are_parsed_and_normalized() -> None:
    settings = _load(
        **_oidc(
            oidc_scopes="openid email, groups openid",
            oidc_allowed_email_domains="Example.TEST, sub.example.test",
            oidc_provisioning="auto",
        )
    )
    assert settings.oidc_scopes == ["openid", "email", "groups"]
    assert settings.oidc_allowed_email_domains == ["example.test", "sub.example.test"]


def test_production_requires_an_https_issuer() -> None:
    production = {
        "app_env": "production",
        "secret_key": "k" * 48,
        "secrets_keyring_file": "/run/secrets/keyring.json",
        "session_cookie_secure": True,
        "cors_origins": "",
    }
    with pytest.raises(ConfigurationError, match="OIDC_ISSUER must use https"):
        _load(**_oidc(oidc_issuer="http://keycloak:8080/realms/acme"), **production)
    assert _load(**_oidc(), **production).oidc_configured


def test_composition_builds_the_client_only_when_configured() -> None:
    http = SafeHttpClient(build_egress_policy(parse_instance_config(b"")))
    assert identity_provider(_load(), http) is None
    assert isinstance(identity_provider(_load(**_oidc()), http), OidcClient)


def test_identity_is_a_network_purpose() -> None:
    config = parse_instance_config(identity_config(8080).encode())
    assert [entry.name for entry in config.allowlist] == ["fake-oidc"]


# --- the client against the fake ------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


Body = Callable[[OidcClient, FakeOidc], Awaitable[Any]]


async def _with_fake(
    fake: FakeOidc, body: Body, *, clock: _Clock | None = None, allow_http: bool = True
) -> Any:
    async with serve(fake.handle) as server:
        fake.port = server.port
        http = SafeHttpClient(
            build_egress_policy(parse_instance_config(identity_config(server.port).encode()))
        )
        client = OidcClient(
            http,
            issuer=fake.issuer,
            client_id=CLIENT_ID,
            client_secret=SecretValue(CLIENT_SECRET),
            scopes=["openid", "email", "profile"],
            allow_http=allow_http,
            monotonic=clock or _Clock(),
        )
        try:
            return await body(client, fake)
        finally:
            await http.aclose()


async def _sign_in(client: OidcClient, fake: FakeOidc, **claims: Any) -> IdentityClaims:
    verifier, nonce = new_code_verifier(), new_state()
    url = await client.authorization_url(
        state=new_state(), nonce=nonce, code_challenge=code_challenge(verifier), redirect_uri=REDIRECT
    )
    code = fake.authorize(url, **claims)
    return await client.authenticate(
        SecretValue(code), code_verifier=SecretValue(verifier), nonce=nonce, redirect_uri=REDIRECT
    )


async def test_the_authorization_url_carries_pkce_state_and_nonce_but_no_secret() -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        verifier = new_code_verifier()
        url = await client.authorization_url(
            state="state-1", nonce="nonce-1", code_challenge=code_challenge(verifier), redirect_uri=REDIRECT
        )
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == fake.issuer + "/auth"
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        assert query == {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT,
            "scope": "openid email profile",
            "state": "state-1",
            "nonce": "nonce-1",
            "code_challenge": code_challenge(verifier),
            "code_challenge_method": "S256",
        }
        assert verifier not in url
        assert CLIENT_SECRET not in url

    await _with_fake(FakeOidc(), body)


@pytest.mark.parametrize("algorithm", ["RS256", "PS256", "ES256"])
async def test_sign_in_with_each_allowed_algorithm(algorithm: str) -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        claims = await _sign_in(client, fake)
        assert claims == IdentityClaims(
            issuer=fake.issuer,
            subject="user-123",
            email="ada@example.test",
            email_verified=True,
            name="Ada Lovelace",
        )

    await _with_fake(FakeOidc(algorithm=algorithm), body)


async def test_the_code_goes_in_the_body_with_basic_client_auth_and_the_verifier() -> None:
    fake = FakeOidc()
    async with serve(fake.handle) as server:
        fake.port = server.port
        http = SafeHttpClient(
            build_egress_policy(parse_instance_config(identity_config(server.port).encode()))
        )
        client = OidcClient(
            http,
            issuer=fake.issuer,
            client_id=CLIENT_ID,
            client_secret=SecretValue(CLIENT_SECRET),
            scopes=["openid"],
            allow_http=True,
        )
        try:
            await _sign_in(client, fake)
        finally:
            await http.aclose()
        token_request = next(request for request in server.requests if request.target.endswith("/token"))
        form = parse_qs(token_request.body.decode())
        assert set(form) == {"grant_type", "code", "redirect_uri", "code_verifier"}
        assert "?" not in token_request.target
        assert CLIENT_SECRET not in token_request.body.decode()


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"email_verified": "true"}, True),
        ({"email_verified": False}, False),
        ({"email_verified": "yes"}, False),
        ({"email_verified": None}, False),
    ],
)
async def test_email_verified_is_true_only_when_the_provider_says_so(
    claims: dict[str, Any], expected: bool
) -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        assert (await _sign_in(client, fake, **claims)).email_verified is expected

    await _with_fake(FakeOidc(), body)


async def test_optional_claims_may_be_missing() -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        claims = await _sign_in(client, fake, email=None, email_verified=None, name=None)
        assert (claims.email, claims.email_verified, claims.name) == (None, False, None)

    await _with_fake(FakeOidc(), body)


# --- the token endpoint ---------------------------------------------------------------------------------


async def test_a_used_code_is_rejected_without_the_provider_description() -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        verifier, nonce = new_code_verifier(), new_state()
        url = await client.authorization_url(
            state=new_state(), nonce=nonce, code_challenge=code_challenge(verifier), redirect_uri=REDIRECT
        )
        code = fake.authorize(url)
        await client.authenticate(
            SecretValue(code), code_verifier=SecretValue(verifier), nonce=nonce, redirect_uri=REDIRECT
        )
        with pytest.raises(IdentityExchangeRejectedError) as raised:
            await client.authenticate(
                SecretValue(code), code_verifier=SecretValue(verifier), nonce=nonce, redirect_uri=REDIRECT
            )
        assert str(raised.value) == "invalid_grant"

    await _with_fake(FakeOidc(), body)


async def test_a_wrong_code_verifier_is_rejected() -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        nonce = new_state()
        url = await client.authorization_url(
            state=new_state(),
            nonce=nonce,
            code_challenge=code_challenge(new_code_verifier()),
            redirect_uri=REDIRECT,
        )
        code = fake.authorize(url)
        with pytest.raises(IdentityExchangeRejectedError):
            await client.authenticate(
                SecretValue(code),
                code_verifier=SecretValue(new_code_verifier()),
                nonce=nonce,
                redirect_uri=REDIRECT,
            )

    await _with_fake(FakeOidc(), body)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (Reply.json({"error": "server_error"}, status=500), IdentityProviderUnavailableError),
        (Reply(200, {"Content-Type": "application/json"}, b"not json"), IdentityProviderUnavailableError),
        (Reply.json({"access_token": "a"}), IdentityTokenInvalidError),
        (Reply.json({"id_token": "x" * 20000}), IdentityTokenInvalidError),
        (Reply.json({"error": "something_custom"}, status=400), IdentityExchangeRejectedError),
    ],
)
async def test_unusable_token_responses(reply: Reply, error: type[Exception]) -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        with pytest.raises(error) as raised:
            await _sign_in(client, fake)
        assert "something_custom" not in str(raised.value)

    await _with_fake(FakeOidc(token_reply=reply), body)


# --- discovery ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"issuer": "http://127.0.0.1:1/realms/other"},
        {"token_endpoint": None},
        {"jwks_uri": "ftp://127.0.0.1/certs"},
        {"authorization_endpoint": "/relative/auth"},
        {"code_challenge_methods_supported": ["plain"]},
        {"response_types_supported": ["id_token"]},
    ],
)
async def test_unusable_discovery_documents(overrides: dict[str, Any]) -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        with pytest.raises(IdentityProviderUnavailableError):
            await client.metadata()

    await _with_fake(FakeOidc(discovery_overrides=overrides), body)


async def test_plain_http_endpoints_need_allow_http() -> None:
    async def body(client: OidcClient, fake: FakeOidc) -> None:
        with pytest.raises(IdentityProviderUnavailableError, match="not an allowed URL"):
            await client.metadata()

    await _with_fake(FakeOidc(), body, allow_http=False)


async def test_discovery_is_cached_and_failures_are_not_retried_at_once() -> None:
    clock = _Clock()

    async def body(client: OidcClient, fake: FakeOidc) -> None:
        discovery = "/realms/acme/.well-known/openid-configuration"
        await client.metadata()
        await client.metadata()
        assert fake.hits[discovery] == 1
        clock.now += 3601
        fake.discovery_overrides = {"issuer": "http://evil.example/realms/acme"}
        stale = await client.metadata()  # refresh fails: the last good document is kept
        assert stale.issuer == fake.issuer
        assert fake.hits[discovery] == 2
        await client.metadata()
        assert fake.hits[discovery] == 2  # no new attempt within 30 s
        clock.now += 31
        fake.discovery_overrides = {}
        await client.metadata()
        assert fake.hits[discovery] == 3

    await _with_fake(FakeOidc(), body, clock=clock)


async def test_an_unreachable_provider_is_unavailable_and_backs_off() -> None:
    clock = _Clock()
    http = SafeHttpClient(build_egress_policy(parse_instance_config(b"")))
    client = OidcClient(
        http,
        issuer="http://127.0.0.1:9/realms/acme",  # not in the allowlist: refused before connecting
        client_id=CLIENT_ID,
        client_secret=SecretValue(CLIENT_SECRET),
        scopes=["openid"],
        allow_http=True,
        monotonic=clock,
    )
    try:
        with pytest.raises(IdentityProviderUnavailableError, match="egress denied"):
            await client.metadata()
        with pytest.raises(IdentityProviderUnavailableError, match="failed recently"):
            await client.metadata()
    finally:
        await http.aclose()


# --- ID token verification ------------------------------------------------------------------------------


async def _verify(fake: FakeOidc, make_token: Callable[[FakeOidc], str], nonce: str = "nonce-1") -> Any:
    async def body(client: OidcClient, fake: FakeOidc) -> IdentityClaims:
        return await client.verify_id_token(make_token(fake), nonce=nonce)

    return await _with_fake(fake, body)


async def test_a_valid_token_verifies() -> None:
    claims = await _verify(FakeOidc(), lambda fake: fake.sign(fake.claims()))
    assert claims.subject == "user-123"


@pytest.mark.parametrize(
    "make_token",
    [
        pytest.param(lambda fake: fake.unsigned(fake.claims()), id="alg-none"),
        pytest.param(lambda fake: fake.hmac_with_public_key(fake.claims()), id="hs256-with-public-key"),
        pytest.param(lambda fake: fake.sign(fake.claims(), algorithm="RS384"), id="rs384-not-allowed"),
        pytest.param(
            lambda fake: fake.sign(fake.claims(), algorithm="ES256", kid="rsa-1"), id="key-type-mismatch"
        ),
        pytest.param(
            lambda fake: FakeOidc(port=fake.port).sign(fake.claims()), id="signed-by-another-key-same-kid"
        ),
        pytest.param(lambda fake: fake.sign(fake.claims())[:-4] + "AAAA", id="tampered-signature"),
        pytest.param(
            lambda fake: _swap_payload(fake.sign(fake.claims()), fake.claims(sub="admin")),
            id="tampered-payload",
        ),
        pytest.param(lambda fake: "not.a.jwt", id="malformed"),
        pytest.param(
            lambda fake: fake.sign(fake.claims(iss="http://127.0.0.1:1/realms/acme")), id="wrong-issuer"
        ),
        pytest.param(lambda fake: fake.sign(fake.claims(aud="another-client")), id="wrong-audience"),
        pytest.param(
            lambda fake: fake.sign(fake.claims(aud=[CLIENT_ID, "another-client"])), id="many-audiences-no-azp"
        ),
        pytest.param(lambda fake: fake.sign(fake.claims(azp="another-client")), id="wrong-azp"),
        pytest.param(lambda fake: fake.sign(fake.claims(exp=int(time.time()) - 120)), id="expired"),
        pytest.param(
            lambda fake: fake.sign(fake.claims(iat=int(time.time()) + 600)), id="issued-in-the-future"
        ),
        pytest.param(lambda fake: fake.sign(fake.claims(nbf=int(time.time()) + 600)), id="not-yet-valid"),
        pytest.param(lambda fake: fake.sign(fake.claims(exp=None)), id="no-exp"),
        pytest.param(lambda fake: fake.sign(fake.claims(iat=None)), id="no-iat"),
        pytest.param(lambda fake: fake.sign(fake.claims(nonce="other")), id="wrong-nonce"),
        pytest.param(lambda fake: fake.sign(fake.claims(nonce=None)), id="no-nonce"),
        pytest.param(lambda fake: fake.sign(fake.claims(sub=None)), id="no-subject"),
        pytest.param(lambda fake: fake.sign(fake.claims(sub="")), id="empty-subject"),
        pytest.param(lambda fake: fake.sign(fake.claims(sub="x" * 256)), id="long-subject"),
        pytest.param(lambda fake: fake.sign(fake.claims(), kid="unknown"), id="unknown-kid"),
    ],
)
async def test_hostile_or_invalid_tokens_are_refused(make_token: Callable[[FakeOidc], str]) -> None:
    with pytest.raises(IdentityTokenInvalidError):
        await _verify(FakeOidc(), make_token)


def _swap_payload(token: str, claims: dict[str, Any]) -> str:
    header, _, signature = token.split(".")
    return f"{header}.{b64url(json.dumps(claims).encode())}.{signature}"


async def test_without_kid_an_ambiguous_key_is_not_guessed() -> None:
    fake = FakeOidc()
    jwks = fake.jwks()
    other = FakeOidc().jwks()["keys"][0]
    fake.jwks_override = {"keys": [{**other, "kid": "rsa-0"}, *jwks["keys"]]}
    with pytest.raises(IdentityTokenInvalidError):
        await _verify(fake, lambda fake: fake.sign(fake.claims(), kid=None))


async def test_azp_with_many_audiences_is_accepted_when_it_is_us() -> None:
    claims = await _verify(
        FakeOidc(), lambda fake: fake.sign(fake.claims(aud=[CLIENT_ID, "other"], azp=CLIENT_ID))
    )
    assert claims.subject == "user-123"


async def test_a_single_key_of_the_type_is_used_without_kid() -> None:
    claims = await _verify(FakeOidc(), lambda fake: fake.sign(fake.claims(), algorithm="ES256", kid=None))
    assert claims.subject == "user-123"


async def test_a_jwk_that_names_another_algorithm_is_not_used() -> None:
    fake = FakeOidc()
    jwks = fake.jwks()
    jwks["keys"][0]["alg"] = "PS256"
    fake.jwks_override = jwks
    with pytest.raises(IdentityTokenInvalidError):
        await _verify(fake, lambda fake: fake.sign(fake.claims(), algorithm="RS256"))


async def test_encryption_keys_and_unknown_keys_are_skipped() -> None:
    fake = FakeOidc()
    jwks = fake.jwks()
    fake.jwks_override = {
        "keys": [
            {**jwks["keys"][0], "use": "enc"},
            {"kty": "OKP", "crv": "X448", "x": "AA", "kid": "weird"},
            "not-a-key",
            jwks["keys"][1],
        ]
    }
    with pytest.raises(IdentityTokenInvalidError):  # the RSA key is for encryption only
        await _verify(fake, lambda fake: fake.sign(fake.claims(), algorithm="RS256"))
    claims = await _verify(fake, lambda fake: fake.sign(fake.claims(), algorithm="ES256"))
    assert claims.subject == "user-123"


async def test_a_rotated_key_is_fetched_once_and_refreshes_are_throttled() -> None:
    clock = _Clock()

    async def body(client: OidcClient, fake: FakeOidc) -> None:
        certs = "/realms/acme/certs"
        await client.verify_id_token(fake.sign(fake.claims()), nonce="nonce-1")
        assert fake.hits[certs] == 1
        clock.now += 61
        fake.rsa_kid = "rsa-2"  # the provider rotates its key
        fake.rsa_key = FakeOidc().rsa_key
        await client.verify_id_token(fake.sign(fake.claims()), nonce="nonce-1")
        assert fake.hits[certs] == 2
        for _ in range(3):  # unknown keys right after a refresh do not hit the provider again
            with pytest.raises(IdentityTokenInvalidError):
                await client.verify_id_token(fake.sign(fake.claims(), kid="rsa-3"), nonce="nonce-1")
        assert fake.hits[certs] == 2

    await _with_fake(FakeOidc(), body, clock=clock)


async def test_no_usable_keys_is_unavailable() -> None:
    fake = FakeOidc(jwks_override={"keys": []})
    with pytest.raises(IdentityProviderUnavailableError):
        await _verify(fake, lambda fake: fake.sign(fake.claims()))

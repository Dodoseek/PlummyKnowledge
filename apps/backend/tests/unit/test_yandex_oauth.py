"""Yandex ID OAuth pieces (ADR-040 §1-§3): the ``[connectors.yandex_disk]`` section, the endpoints and
download links, the error mapping and the adapter against a fake Yandex ID on loopback."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest

from plummy.application.sources.oauth import code_challenge, device_id, new_code_verifier, new_state
from plummy.application.sources.ports import (
    ConnectorAccessTokenRejectedError,
    ConnectorAuthRevokedError,
    ConnectorEgressDeniedError,
    ConnectorFileTooLargeError,
    ConnectorInvalidResponseError,
    ConnectorNotFoundError,
    ConnectorPermissionDeniedError,
    ConnectorQuotaExceededError,
    ConnectorRateLimitedError,
    ConnectorTransientError,
    OAuthCodeRejectedError,
    OAuthExchangeError,
)
from plummy.composition import load_config
from plummy.core.config import ConfigurationError
from plummy.core.instance_config import build_egress_policy, parse_instance_config
from plummy.domain.knowledge import DataSourceType
from plummy.domain.secrets import SecretValue
from plummy.domain.sources import OAUTH_SOURCE_TYPES, default_sync_interval
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.yandex_common import YandexEndpoints, api_error
from plummy.infrastructure.integrations.sources.yandex_oauth import YandexOAuthClient
from tests.conftest import VALID_SECRET_KEY, make_settings
from tests.fake_http import Reply, serve
from tests.fake_yandex import CLIENT_ID, CLIENT_SECRET, FakeYandex, connector_config

REDIRECT = "https://plummy.example/api/v1/data-sources/oauth/callback"


def _client(http: SafeHttpClient, endpoints: YandexEndpoints | None = None) -> YandexOAuthClient:
    return YandexOAuthClient(
        http, client_id=CLIENT_ID, client_secret=SecretValue(CLIENT_SECRET), endpoints=endpoints
    )


# --- types, configuration and endpoints -----------------------------------------------------------------


def test_yandex_disk_is_an_oauth_source_type_that_syncs_hourly() -> None:
    assert DataSourceType.YANDEX_DISK in OAUTH_SOURCE_TYPES
    assert default_sync_interval(DataSourceType.YANDEX_DISK) == 60
    assert default_sync_interval(DataSourceType.GOOGLE_DRIVE) == 15


def test_connector_section_is_parsed() -> None:
    config = parse_instance_config(connector_config(8080).encode())
    assert config.yandex_disk is not None
    endpoints = YandexEndpoints.from_config(config.yandex_disk)
    assert endpoints.api_url == "http://127.0.0.1:8080/v1/disk"
    assert endpoints.revoke_url == "http://127.0.0.1:8080/revoke_token"
    assert endpoints.code_url == "http://127.0.0.1:8080/verification_code"
    assert endpoints.link_hosts == frozenset()
    assert endpoints.links_at_api_origin


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ('[connectors.yandex_disk]\nauth_url = "http://x/a"\n', "must have exactly"),
        (
            '[connectors.yandex_disk]\nauth_url = "x"\ntoken_url = "http://x/t"\nrevoke_url = "http://x/r"\n'
            'api_url = "http://x/v1/disk"\ncode_url = "http://x/c"\ndownload_hosts = []\n',
            "not a valid",
        ),
        ("[connectors.dropbox]\n", "may contain only"),
    ],
)
def test_invalid_connector_sections(section: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        parse_instance_config(section.encode())


def test_replacement_endpoints_are_refused_in_production(tmp_path: Path) -> None:
    path = tmp_path / "plummy.toml"
    path.write_text(connector_config(8080))
    assert load_config(make_settings(config_file=path)).yandex_disk is not None
    production = make_settings(
        app_env="production", config_file=path, secret_key=VALID_SECRET_KEY, session_cookie_secure=True
    )
    with pytest.raises(ConfigurationError, match=r"\[connectors.yandex_disk\] is not allowed"):
        load_config(production)


def test_the_real_endpoints_are_fixed() -> None:
    endpoints = YandexEndpoints()
    assert endpoints.auth_url == "https://oauth.yandex.ru/authorize"
    assert endpoints.token_url == "https://oauth.yandex.ru/token"
    assert endpoints.revoke_url == "https://oauth.yandex.ru/revoke_token"
    assert endpoints.api_url == "https://cloud-api.yandex.net/v1/disk"
    assert endpoints.code_url == "https://oauth.yandex.ru/verification_code"
    assert endpoints.redirects.allows_host("s123vla.storage.yandex.net")
    assert not endpoints.redirects.allows_host("evil.example")


@pytest.mark.parametrize(
    ("href", "allowed"),
    [
        ("https://downloader.disk.yandex.ru/disk/abc?uid=1&sign=x", True),
        ("https://downloader.dst.yandex.ru/disk/abc", True),
        ("https://downloader.disk.yandex.ru:443/disk/abc", True),
        ("http://downloader.disk.yandex.ru/disk/abc", False),  # not https: the token would travel in clear
        ("https://downloader.disk.yandex.ru:8443/disk/abc", False),
        ("https://user@downloader.disk.yandex.ru/disk/abc", False),
        ("https://evil.example/disk/abc", False),
        ("https://downloader.disk.yandex.ru.evil.example/x", False),
        ("https://cloud-api.yandex.net/v1/disk", False),
        ("https://[::1/x", False),
        ("//downloader.disk.yandex.ru/x", False),
    ],
)
def test_download_links_go_to_the_downloader_hosts_only(href: str, allowed: bool) -> None:
    assert YandexEndpoints().allows_link(href) is allowed


def test_in_a_test_environment_links_may_point_at_the_api_origin() -> None:
    endpoints = YandexEndpoints.from_config(
        parse_instance_config(connector_config(8080).encode()).yandex_disk
    )
    assert endpoints.allows_link("http://127.0.0.1:8080/download/k?x=1")
    assert not endpoints.allows_link("http://127.0.0.1:8081/download/k")
    assert not endpoints.allows_link("https://downloader.disk.yandex.ru/x")  # the fake has no downloader


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAccessTokenRejectedError),
        (403, ConnectorPermissionDeniedError),
        (404, ConnectorNotFoundError),
        (413, ConnectorFileTooLargeError),
        (423, ConnectorTransientError),
        (429, ConnectorRateLimitedError),
        (500, ConnectorTransientError),
        (503, ConnectorTransientError),
        (507, ConnectorQuotaExceededError),
        (400, ConnectorInvalidResponseError),
        (406, ConnectorInvalidResponseError),
    ],
)
def test_disk_errors_are_typed_without_their_text(status: int, error: type[Exception]) -> None:
    response = httpx.Response(
        status, json={"message": "Файл disk:/Секрет.pdf", "description": "x", "error": "SomeError"}
    )
    mapped = api_error(response)
    assert isinstance(mapped, error)
    assert "Секрет" not in str(mapped)


def test_retry_after_is_kept_for_throttling() -> None:
    mapped = api_error(httpx.Response(429, headers={"Retry-After": "7"}))
    assert isinstance(mapped, ConnectorRateLimitedError)
    assert mapped.retry_after_seconds == 7


# --- the authorization request ----------------------------------------------------------------------------


def test_authorization_url_asks_disk_read_with_pkce_and_a_device() -> None:
    client = _client(SafeHttpClient(build_egress_policy(parse_instance_config(b""))))
    verifier, device = new_code_verifier(), str(uuid4())
    url = client.authorization_url(
        state="s" * 32, code_challenge=code_challenge(verifier), redirect_uri=REDIRECT, device_id=device
    )
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "oauth.yandex.ru", "/authorize")
    query = {key: values[0] for key, values in parse_qs(parts.query).items()}
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT
    assert query["response_type"] == "code"
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"] == code_challenge(verifier)
    assert query["force_confirm"] == "yes"
    assert query["scope"].split() == ["cloud_api:disk.read", "cloud_api:disk.info"]
    assert query["device_id"] == device
    assert query["device_name"] == "PlummyKnowledge"
    assert verifier not in url
    assert CLIENT_SECRET not in url


@pytest.mark.parametrize("device", ["short", "x" * 51, "with\nnewline"])
def test_a_malformed_device_is_refused(device: str) -> None:
    client = _client(SafeHttpClient(build_egress_policy(parse_instance_config(b""))))
    with pytest.raises(ValueError, match="device_id"):
        client.authorization_url(state="s", code_challenge="c", redirect_uri=REDIRECT, device_id=device)


@pytest.mark.parametrize(
    ("granted", "enough"),
    [
        (("cloud_api:disk.read", "cloud_api:disk.info"), True),
        (("cloud_api:disk.read",), True),
        (("CLOUD_API:DISK.READ",), True),
        (("cloud_api:disk.info",), False),
        (("cloud_api:disk.app_folder",), False),
        ((), False),
    ],
)
def test_required_scopes(granted: tuple[str, ...], enough: bool) -> None:
    client = _client(SafeHttpClient(build_egress_policy(parse_instance_config(b""))))
    assert client.has_required_scopes(granted) is enough


# --- the adapter against the fake -----------------------------------------------------------------------


class _Adapter:
    def __init__(self, port: int) -> None:
        config = parse_instance_config(connector_config(port).encode())
        self.http = SafeHttpClient(build_egress_policy(config))
        self.client = _client(self.http, YandexEndpoints.from_config(config.yandex_disk))


async def _with_fake(yandex: FakeYandex, body: Any) -> Any:
    async with serve(yandex.handle) as server:
        adapter = _Adapter(server.port)
        try:
            return await body(adapter.client, server)
        finally:
            await adapter.http.aclose()


async def _grant(yandex: FakeYandex, client: YandexOAuthClient, device: str | None = "device-1234") -> Any:
    verifier = new_code_verifier()
    url = client.authorization_url(
        state=new_state(), code_challenge=code_challenge(verifier), redirect_uri=REDIRECT, device_id=device
    )
    code, _ = yandex.authorize(url)
    return await client.exchange_code(
        SecretValue(code), code_verifier=SecretValue(verifier), redirect_uri=REDIRECT, device_id=device
    )


async def test_exchange_and_refresh_with_a_new_refresh_token() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, server: Any) -> None:
        grant = await _grant(yandex, client)
        assert grant.refresh_token is not None
        assert grant.granted_scopes == ("cloud_api:disk.read", "cloud_api:disk.info")  # no ``scope``: all
        assert client.has_required_scopes(grant.granted_scopes)
        assert grant.expires_in_seconds == 31536000
        assert await client.account_label(grant.access_token) == "Disk Bot <disk-bot>"
        refreshed = await client.refresh(grant.refresh_token)
        assert refreshed.refresh_token is not None
        assert refreshed.refresh_token.reveal() != grant.refresh_token.reveal()
        with pytest.raises(ConnectorAuthRevokedError):  # the old one died
            await client.refresh(grant.refresh_token)
        for request in server.requests:  # secrets only in bodies and headers, never in URLs
            assert CLIENT_SECRET not in request.target
            assert grant.refresh_token.reveal() not in request.target
            assert grant.access_token.reveal() not in request.target
        exchange = yandex.token_requests[0]
        assert exchange["device_id"] == "device-1234"
        assert exchange["client_secret"] == CLIENT_SECRET
        assert "redirect_uri" not in exchange
        api = [request for request in server.requests if request.target.startswith("/v1/disk")]
        assert api[0].headers["authorization"] == f"OAuth {grant.access_token.reveal()}"

    await _with_fake(yandex, body)


async def test_fewer_rights_are_reported_in_scope() -> None:
    yandex = FakeYandex(granted_scope="cloud_api:disk.info")

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        assert grant.granted_scopes == ("cloud_api:disk.info",)
        assert not client.has_required_scopes(grant.granted_scopes)

    await _with_fake(yandex, body)


async def test_revoke_refreshes_and_revokes_the_device_token() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        assert await client.revoke(grant.refresh_token) is True
        assert yandex.refresh_tokens == {}
        assert yandex.access_tokens == {}
        revoked = yandex.revoke_requests[-1]
        assert revoked["access_token"] not in (grant.refresh_token.reveal(), grant.access_token.reveal())
        with pytest.raises(ConnectorAuthRevokedError):
            await client.refresh(grant.refresh_token)

    await _with_fake(yandex, body)


async def test_revoke_of_an_access_token_after_a_refused_connection() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        assert await client.revoke(grant.access_token) is True
        assert yandex.revoke_requests[-1]["access_token"] == grant.access_token.reveal()
        assert yandex.access_tokens == {}

    await _with_fake(yandex, body)


async def test_a_token_without_device_cannot_be_revoked_at_yandex() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client, device=None)
        assert await client.revoke(grant.refresh_token) is False

    await _with_fake(yandex, body)


async def test_revoke_of_an_already_dead_token_succeeds() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        yandex.revoke_all()
        assert await client.revoke(grant.refresh_token) is True

    await _with_fake(yandex, body)


async def test_revoke_failures_are_errors_for_the_caller_to_log() -> None:
    async with serve(lambda _request: Reply.json({"error": "server_error"}, status=500)) as server:
        adapter = _Adapter(server.port)
        with pytest.raises(ConnectorTransientError):
            await adapter.client.revoke(SecretValue("token"))
        await adapter.http.aclose()


async def test_a_dead_refresh_token_means_revoked() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        yandex.revoke_all()
        with pytest.raises(ConnectorAuthRevokedError):
            await client.refresh(grant.refresh_token)

    await _with_fake(yandex, body)


async def test_wrong_verifier_reused_code_and_other_device_are_refused_codes() -> None:
    yandex = FakeYandex()
    verifier = new_code_verifier()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        url = client.authorization_url(
            state=new_state(),
            code_challenge=code_challenge(verifier),
            redirect_uri=REDIRECT,
            device_id="dev-1234",
        )
        code, _ = yandex.authorize(url)
        with pytest.raises(OAuthCodeRejectedError):
            await client.exchange_code(
                SecretValue(code), code_verifier=SecretValue(new_code_verifier()), redirect_uri=REDIRECT
            )
        code, _ = yandex.authorize(url)
        with pytest.raises(OAuthCodeRejectedError):
            await client.exchange_code(
                SecretValue(code),
                code_verifier=SecretValue(verifier),
                redirect_uri=REDIRECT,
                device_id="dev-9999",
            )
        code, _ = yandex.authorize(url)
        await client.exchange_code(
            SecretValue(code),
            code_verifier=SecretValue(verifier),
            redirect_uri=REDIRECT,
            device_id="dev-1234",
        )
        with pytest.raises(OAuthCodeRejectedError):
            await client.exchange_code(
                SecretValue(code),
                code_verifier=SecretValue(verifier),
                redirect_uri=REDIRECT,
                device_id="dev-1234",
            )

    await _with_fake(yandex, body)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (Reply.json({"error": "server_error"}, status=503), ConnectorTransientError),
        (Reply.json({"error": "invalid_request"}, status=400), OAuthExchangeError),
        (Reply.json({"error": "invalid_client"}, status=401), OAuthExchangeError),
        (Reply.json({"error": "bad_verification_code"}, status=400), OAuthCodeRejectedError),
        (Reply.json({"error": "invalid_grant"}, status=400), OAuthCodeRejectedError),
        (Reply(200, {"Content-Type": "application/json"}, b"not json"), ConnectorInvalidResponseError),
        (Reply.json({"token_type": "bearer"}), ConnectorInvalidResponseError),
        (Reply.json({"access_token": "a" * 5000}), ConnectorInvalidResponseError),
        (Reply.json({"access_token": "a", "refresh_token": 5}), ConnectorInvalidResponseError),
        (Reply.json({"access_token": "a", "scope": ["x"]}), ConnectorInvalidResponseError),
    ],
)
async def test_token_endpoint_answers_are_typed(reply: Reply, error: type[Exception]) -> None:
    async with serve(lambda _request: reply) as server:
        adapter = _Adapter(server.port)
        with pytest.raises(error) as raised:
            await adapter.client.exchange_code(
                SecretValue("1234567"), code_verifier=SecretValue("v" * 43), redirect_uri=REDIRECT
            )
        assert raised.type is error  # only a refused code may be entered again
        await adapter.http.aclose()


async def test_grant_without_refresh_token_is_returned_as_is() -> None:
    reply = Reply.json({"access_token": "a", "expires_in": "3599", "token_type": "bearer"})
    async with serve(lambda _request: reply) as server:
        adapter = _Adapter(server.port)
        grant = await adapter.client.exchange_code(
            SecretValue("1234567"), code_verifier=SecretValue("v" * 43), redirect_uri=REDIRECT
        )
        await adapter.http.aclose()
    assert (grant.refresh_token, grant.expires_in_seconds) == (None, 3599)


async def test_the_real_endpoints_are_not_reachable_without_the_allowlist() -> None:
    http = SafeHttpClient(build_egress_policy(parse_instance_config(b"")))
    endpoints = YandexEndpoints(token_url="http://127.0.0.1:9/token", api_url="http://127.0.0.1:9/v1/disk")
    with pytest.raises(ConnectorEgressDeniedError):
        await _client(http, endpoints).refresh(SecretValue("refresh"))
    with pytest.raises(ConnectorEgressDeniedError):
        await _client(http, endpoints).account_label(SecretValue("access"))
    await http.aclose()


@pytest.mark.parametrize(
    ("user", "label"),
    [
        ({"login": "bot", "display_name": "Bot Name"}, "Bot Name <bot>"),
        ({"login": "bot", "display_name": "bot"}, "bot"),
        ({"login": "bot"}, "bot"),
        ({"display_name": "Bot"}, "Bot"),
        ({"display_name": " ", "login": 5}, None),
    ],
)
async def test_account_label_shapes(user: dict[str, Any], label: str | None) -> None:
    yandex = FakeYandex(user=user)

    async def body(client: YandexOAuthClient, _: Any) -> None:
        grant = await _grant(yandex, client)
        assert await client.account_label(grant.access_token) == label

    await _with_fake(yandex, body)


async def test_account_label_errors_are_typed() -> None:
    yandex = FakeYandex()

    async def body(client: YandexOAuthClient, _: Any) -> None:
        with pytest.raises(ConnectorAccessTokenRejectedError):
            await client.account_label(SecretValue("unknown-token"))

    await _with_fake(yandex, body)


def test_each_connection_gets_its_own_device_that_does_not_reveal_the_verifier() -> None:
    first, second = new_code_verifier(), new_code_verifier()
    assert device_id(first) == device_id(first)
    assert device_id(first) != device_id(second)
    assert len(device_id(first)) == 32
    assert device_id(first) not in (first, code_challenge(first))

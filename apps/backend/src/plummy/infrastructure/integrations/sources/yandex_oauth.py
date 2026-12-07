"""Yandex ID OAuth 2.0 for the Yandex Disk connector (ADR-040 §1, §2): Authorization Code with PKCE S256,
refresh, revocation of device-bound tokens, and the account label. Plain HTTP through ``SafeHttpClient``.

Yandex revokes only tokens issued for a device (``device_id``): the connection asks for one, named after the
source, and :meth:`YandexOAuthClient.revoke` refreshes the stored token to get an access token and revokes it.

Tokens, codes, verifiers and the client secret go only into request bodies (never into URLs, logs or errors).
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from typing import Final
from urllib.parse import urlencode

import httpx

from plummy.application.sources.ports import (
    ConnectorAuthRevokedError,
    ConnectorEgressDeniedError,
    ConnectorError,
    ConnectorInvalidResponseError,
    ConnectorTransientError,
    OAuthCodeRejectedError,
    OAuthExchangeError,
    OAuthGrant,
)
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.knowledge import DataSourceType
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.connector_http import MAX_JSON_BYTES, TIMEOUT, json_object
from plummy.infrastructure.integrations.sources.yandex_common import (
    AUTH_SCHEME,
    PROVIDER_TYPE,
    REQUESTED_SCOPES,
    REQUIRED_SCOPES,
    YandexEndpoints,
    api_error,
)

FORM: Final = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
MAX_TOKEN_LENGTH: Final = 4096
DEVICE_NAME: Final = "PlummyKnowledge"
# 6-50 printable ASCII characters (Yandex ID); a UUID of the source fits.
_DEVICE_ID: Final = re.compile(r"[!-~]{6,50}")
# The refresh token is no longer usable: expired, revoked, the password changed or the app was removed.
_REVOKED_ERRORS: Final = frozenset({"invalid_grant", "unauthorized_client"})
# The authorization code itself was refused (wrong, expired or already used).
_CODE_ERRORS: Final = frozenset({"invalid_grant", "bad_verification_code"})
_DEFAULT_EXPIRES: Final = 3600


def _device(device_id: str | None) -> dict[str, str]:
    if device_id is None:
        return {}
    if _DEVICE_ID.fullmatch(device_id) is None:
        raise ValueError("device_id must be 6-50 printable ASCII characters")
    return {"device_id": device_id, "device_name": DEVICE_NAME}


class YandexOAuthClient:
    def __init__(
        self,
        http: SafeHttpClient,
        *,
        client_id: str,
        client_secret: SecretValue,
        endpoints: YandexEndpoints | None = None,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._endpoints = endpoints or YandexEndpoints()

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.YANDEX_DISK

    @property
    def required_scopes(self) -> tuple[str, ...]:
        return REQUESTED_SCOPES

    @property
    def code_redirect_uri(self) -> str | None:
        """Yandex apps for API access cannot set their own redirect URI: Yandex shows the code on this page
        and the user pastes it into the app (ADR-040 §1a)."""
        return self._endpoints.code_url

    def has_required_scopes(self, granted: Sequence[str]) -> bool:
        normalized = {scope.strip().lower() for scope in granted}
        return all(scope in normalized for scope in REQUIRED_SCOPES)

    def authorization_url(
        self, *, state: str, code_challenge: str, redirect_uri: str, device_id: str | None = None
    ) -> str:
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "scope": " ".join(REQUESTED_SCOPES),
                "force_confirm": "yes",  # the administrator picks the service account explicitly
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                **_device(device_id),
            }
        )
        return f"{self._endpoints.auth_url}?{query}"

    async def _post_form(self, url: str, form: dict[str, str]) -> httpx.Response:
        try:
            return await self._http.request(
                "POST",
                url,
                purpose=EgressPurpose.CONNECTOR,
                provider_type=PROVIDER_TYPE,
                headers=FORM,
                content=urlencode(form).encode("utf-8"),
                timeout=TIMEOUT,
                max_response_bytes=MAX_JSON_BYTES,
            )
        except EgressDeniedError:
            raise ConnectorEgressDeniedError() from None
        except ResponseTooLargeError:
            raise ConnectorInvalidResponseError("response too large") from None
        except httpx.HTTPError as exc:
            raise ConnectorTransientError(type(exc).__name__) from None

    @staticmethod
    def _error(response: httpx.Response) -> str:
        with contextlib.suppress(ConnectorError):
            return str(json_object(response).get("error", ""))
        return ""

    def _grant(self, response: httpx.Response, *, refreshing: bool) -> OAuthGrant:
        if response.status_code in (400, 401):
            error = self._error(response)
            if refreshing and error in _REVOKED_ERRORS:
                raise ConnectorAuthRevokedError()
            if not refreshing and error in _CODE_ERRORS:
                raise OAuthCodeRejectedError()  # mistyped, expired or used: the user may enter it again
            raise OAuthExchangeError(f"status {response.status_code}")
        if response.status_code != 200:
            raise ConnectorTransientError(f"status {response.status_code}")
        data = json_object(response)
        access = data.get("access_token")
        if not isinstance(access, str) or not 0 < len(access) <= MAX_TOKEN_LENGTH:
            raise ConnectorInvalidResponseError("no access token")
        refresh = data.get("refresh_token")
        if refresh is not None and (not isinstance(refresh, str) or not 0 < len(refresh) <= MAX_TOKEN_LENGTH):
            raise ConnectorInvalidResponseError("invalid refresh token")
        # ``scope`` comes only when fewer rights were granted than requested (Yandex ID).
        scope = data.get("scope")
        granted: tuple[str, ...]
        if scope is None:
            granted = REQUESTED_SCOPES
        elif isinstance(scope, str):
            granted = tuple(scope.split())
        else:
            raise ConnectorInvalidResponseError("invalid scope")
        expires = data.get("expires_in", _DEFAULT_EXPIRES)
        if isinstance(expires, str) and expires.isdigit():
            expires = int(expires)
        return OAuthGrant(
            access_token=SecretValue(access),
            refresh_token=SecretValue(refresh) if isinstance(refresh, str) else None,
            granted_scopes=granted,
            expires_in_seconds=(
                expires
                if isinstance(expires, int) and not isinstance(expires, bool) and expires > 0
                else _DEFAULT_EXPIRES
            ),
        )

    def _client(self) -> dict[str, str]:
        return {"client_id": self._client_id, "client_secret": self._client_secret.reveal()}

    async def exchange_code(
        self,
        code: SecretValue,
        *,
        code_verifier: SecretValue,
        redirect_uri: str,
        device_id: str | None = None,
    ) -> OAuthGrant:
        del redirect_uri  # the code page of the app (ADR-040 §1a); Yandex does not take it here
        response = await self._post_form(
            self._endpoints.token_url,
            {
                "grant_type": "authorization_code",
                "code": code.reveal(),
                "code_verifier": code_verifier.reveal(),
                **self._client(),
                **_device(device_id),
            },
        )
        return self._grant(response, refreshing=False)

    async def refresh(self, refresh_token: SecretValue) -> OAuthGrant:
        response = await self._post_form(
            self._endpoints.token_url,
            {"grant_type": "refresh_token", "refresh_token": refresh_token.reveal(), **self._client()},
        )
        grant = self._grant(response, refreshing=True)
        return OAuthGrant(  # a new refresh token replaces the stored one
            access_token=grant.access_token,
            refresh_token=grant.refresh_token or refresh_token,
            granted_scopes=grant.granted_scopes,
            expires_in_seconds=grant.expires_in_seconds,
        )

    async def revoke(self, token: SecretValue) -> bool:
        """``token`` is the stored refresh token (or, right after a refused connection, an access token).
        ``False`` when Yandex cannot revoke it (a token without ``device_id``): it is only removed locally."""
        access = token
        with contextlib.suppress(ConnectorAuthRevokedError):
            access = (await self.refresh(token)).access_token  # not a refresh token or no longer valid
        response = await self._post_form(
            self._endpoints.revoke_url, {"access_token": access.reveal(), **self._client()}
        )
        if response.status_code == 200:
            return True
        if response.status_code == 400:
            error = self._error(response)
            if error == "unsupported_token_type":
                return False
            if error == "invalid_grant":
                return True  # not a token of this app (any more): nothing left to revoke
            raise OAuthExchangeError(f"revoke {error or 'refused'}"[:64])
        raise ConnectorTransientError(f"status {response.status_code}")

    async def account_label(self, access_token: SecretValue) -> str | None:
        """``user`` of ``GET /v1/disk`` (the ``login:*`` rights are not available to API apps)."""
        try:
            response = await self._http.request(
                "GET",
                self._endpoints.api_url,
                purpose=EgressPurpose.CONNECTOR,
                provider_type=PROVIDER_TYPE,
                headers={
                    "Authorization": f"{AUTH_SCHEME} {access_token.reveal()}",
                    "Accept": "application/json",
                },
                timeout=TIMEOUT,
                max_response_bytes=MAX_JSON_BYTES,
            )
        except EgressDeniedError:
            raise ConnectorEgressDeniedError() from None
        except ResponseTooLargeError:
            raise ConnectorInvalidResponseError("response too large") from None
        except httpx.HTTPError as exc:
            raise ConnectorTransientError(type(exc).__name__) from None
        if response.status_code != 200:
            raise api_error(response)
        user = json_object(response).get("user")
        if not isinstance(user, dict):
            return None
        name, login = user.get("display_name"), user.get("login")
        name = name if isinstance(name, str) and name.strip() else None
        login = login if isinstance(login, str) and login.strip() else None
        if name and login and name != login:
            return f"{name} <{login}>"
        return login or name

"""Microsoft identity platform OAuth 2.0 for the Microsoft 365 connector (ADR-021 §2, §3, §7): Authorization
Code with PKCE S256 against one tenant, refresh with rotation, and the account label. Plain HTTP through
``SafeHttpClient``; no MSAL or Graph SDK.

Microsoft has no endpoint that revokes one refresh token, so :meth:`MicrosoftOAuthClient.revoke` reports that
nothing was revoked; disconnecting deletes the stored token (ADR-021 §7).

Tokens, codes, verifiers and the client secret go only into request bodies (never into URLs, logs or errors).
"""

from __future__ import annotations

import contextlib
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
    OAuthExchangeError,
    OAuthGrant,
)
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.knowledge import DataSourceType
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.sources.connector_http import MAX_JSON_BYTES, TIMEOUT, json_object
from plummy.infrastructure.integrations.sources.microsoft_common import (
    PROVIDER_TYPE,
    REQUESTED_SCOPES,
    REQUIRED_SCOPES,
    MicrosoftEndpoints,
    api_error,
    normalize_scope,
)

FORM: Final = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
MAX_TOKEN_LENGTH: Final = 16384  # Entra access tokens are JWTs and may be several kilobytes long
# The refresh token is no longer usable: expired, revoked, the password changed or consent withdrawn.
_REVOKED_ERRORS: Final = frozenset({"invalid_grant", "interaction_required", "unauthorized_client"})


class MicrosoftOAuthClient:
    def __init__(
        self,
        http: SafeHttpClient,
        *,
        client_id: str,
        client_secret: SecretValue,
        endpoints: MicrosoftEndpoints,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._endpoints = endpoints

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.MICROSOFT_365

    @property
    def code_redirect_uri(self) -> str | None:
        return None  # the provider redirects to our callback

    @property
    def required_scopes(self) -> tuple[str, ...]:
        return REQUESTED_SCOPES

    def has_required_scopes(self, granted: Sequence[str]) -> bool:
        normalized = {normalize_scope(scope) for scope in granted}
        return all(scope in normalized for scope in REQUIRED_SCOPES)

    def authorization_url(
        self, *, state: str, code_challenge: str, redirect_uri: str, device_id: str | None = None
    ) -> str:
        del device_id  # device-bound tokens are a Yandex notion (ADR-040 §2)
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "response_mode": "query",
                "scope": " ".join(REQUESTED_SCOPES),
                "prompt": "select_account",  # the administrator picks the service account explicitly
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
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
                content=urlencode(form).encode("ascii"),
                timeout=TIMEOUT,
                max_response_bytes=MAX_JSON_BYTES,
            )
        except EgressDeniedError:
            raise ConnectorEgressDeniedError() from None
        except ResponseTooLargeError:
            raise ConnectorInvalidResponseError("response too large") from None
        except httpx.HTTPError as exc:
            raise ConnectorTransientError(type(exc).__name__) from None

    def _grant(self, response: httpx.Response, *, refreshing: bool) -> OAuthGrant:
        if response.status_code in (400, 401):
            error = ""
            with contextlib.suppress(ConnectorError):
                error = str(json_object(response).get("error", ""))
            if error in _REVOKED_ERRORS:
                raise ConnectorAuthRevokedError() if refreshing else OAuthExchangeError("invalid_grant")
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
        scope = data.get("scope", "")
        expires = data.get("expires_in", 3600)
        if isinstance(expires, str) and expires.isdigit():
            expires = int(expires)
        return OAuthGrant(
            access_token=SecretValue(access),
            refresh_token=SecretValue(refresh) if isinstance(refresh, str) else None,
            granted_scopes=tuple(scope.split()) if isinstance(scope, str) else (),
            expires_in_seconds=expires if isinstance(expires, int) and expires > 0 else 3600,
        )

    async def exchange_code(
        self,
        code: SecretValue,
        *,
        code_verifier: SecretValue,
        redirect_uri: str,
        device_id: str | None = None,
    ) -> OAuthGrant:
        del device_id
        response = await self._post_form(
            self._endpoints.token_url,
            {
                "grant_type": "authorization_code",
                "code": code.reveal(),
                "code_verifier": code_verifier.reveal(),
                "redirect_uri": redirect_uri,
                "scope": " ".join(REQUESTED_SCOPES),
                "client_id": self._client_id,
                "client_secret": self._client_secret.reveal(),
            },
        )
        return self._grant(response, refreshing=False)

    async def refresh(self, refresh_token: SecretValue) -> OAuthGrant:
        response = await self._post_form(
            self._endpoints.token_url,
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token.reveal(),
                "scope": " ".join(REQUESTED_SCOPES),
                "client_id": self._client_id,
                "client_secret": self._client_secret.reveal(),
            },
        )
        grant = self._grant(response, refreshing=True)
        return OAuthGrant(  # Microsoft rotates the refresh token: the new one replaces the stored one
            access_token=grant.access_token,
            refresh_token=grant.refresh_token or refresh_token,
            granted_scopes=grant.granted_scopes,
            expires_in_seconds=grant.expires_in_seconds,
        )

    async def revoke(self, token: SecretValue) -> bool:
        del token  # no per-token revocation in the Microsoft identity platform (ADR-021 §7)
        return False

    async def account_label(self, access_token: SecretValue) -> str | None:
        try:
            response = await self._http.request(
                "GET",
                f"{self._endpoints.api_url}/me",
                purpose=EgressPurpose.CONNECTOR,
                provider_type=PROVIDER_TYPE,
                headers={"Authorization": f"Bearer {access_token.reveal()}", "Accept": "application/json"},
                params={"$select": "displayName,userPrincipalName"},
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
        user = json_object(response)
        name, principal = user.get("displayName"), user.get("userPrincipalName")
        name = name if isinstance(name, str) and name.strip() else None
        principal = principal if isinstance(principal, str) and principal.strip() else None
        if name and principal:
            return f"{name} <{principal}>"
        return principal or name

"""The OpenID Connect client of the sign-in (ADR-026 §1-§3): discovery, signing keys, the code exchange and ID
token verification. Plain HTTP through ``SafeHttpClient`` (purpose ``identity``); signatures through PyJWT.

- Discovery must name exactly the configured issuer; its endpoints are absolute ``https`` URLs (``http`` only
  outside production). It is cached for an hour; after a failure it is retried at most every 30 seconds.
- ID tokens: ``RS256``, ``PS256`` or ``ES256`` only, chosen by us and matched to the key type, never taken on
  trust from the token (``none`` and ``HS*`` are always refused). The key comes from ``jwks_uri`` by ``kid``;
  an unknown ``kid`` refreshes the key set at most once a minute. Claims: ``iss`` exact, ``aud``/``azp``,
  ``exp``/``iat``/``nbf`` with 60 s leeway, ``nonce``, ``sub``.
- The authorization code, the code verifier, the client secret and the provider's tokens go only into request
  bodies and headers; they are never logged, returned or kept after :meth:`OidcClient.authenticate`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
from jwt.exceptions import InvalidTokenError, PyJWTError

from plummy.application.ports import (
    IdentityClaims,
    IdentityExchangeRejectedError,
    IdentityProviderUnavailableError,
    IdentityTokenInvalidError,
)
from plummy.core.network.errors import EgressDeniedError, ResponseTooLargeError
from plummy.core.network.policy import EgressPurpose
from plummy.domain.secrets import SecretValue
from plummy.infrastructure.http.safe_client import SafeHttpClient

PROVIDER_TYPE: Final = "oidc"
# Key type each accepted algorithm needs; HMAC and "none" are not here and so never accepted.
ALGORITHMS: Final[Mapping[str, str]] = {"RS256": "RSA", "PS256": "RSA", "ES256": "EC"}
LEEWAY_SECONDS: Final = 60
METADATA_TTL_SECONDS: Final = 3600.0
RETRY_AFTER_FAILURE_SECONDS: Final = 30.0
KEYS_REFRESH_SECONDS: Final = 60.0
MAX_DOCUMENT_BYTES: Final = 512 * 1024
MAX_ID_TOKEN_LENGTH: Final = 16384
MAX_SUBJECT_LENGTH: Final = 255
TIMEOUT: Final = httpx.Timeout(15.0, connect=5.0)
# Error codes of the token endpoint that mean "this code is not usable" (RFC 6749 §5.2).
_REJECTED_ERRORS: Final = frozenset(
    {"invalid_grant", "invalid_request", "invalid_client", "unauthorized_client", "unsupported_grant_type"}
)

Monotonic = Callable[[], float]


@dataclass(frozen=True, slots=True)
class ProviderMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass(frozen=True, slots=True)
class _SigningKey:
    key_id: str | None
    key_type: str
    algorithm: str | None  # the JWK's own "alg", if it names one
    key: Any


def _client_secret_basic(client_id: str, client_secret: SecretValue) -> str:
    # RFC 6749 §2.3.1: both parts form-urlencoded before Basic encoding.
    pair = f"{quote(client_id, safe='')}:{quote(client_secret.reveal(), safe='')}"
    return "Basic " + base64.b64encode(pair.encode()).decode("ascii")


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        data = json.loads(response.content)
    except (ValueError, UnicodeDecodeError):
        raise IdentityProviderUnavailableError("not JSON") from None
    if not isinstance(data, dict):
        raise IdentityProviderUnavailableError("not a JSON object")
    return data


class OidcClient:
    def __init__(
        self,
        http: SafeHttpClient,
        *,
        issuer: str,
        client_id: str,
        client_secret: SecretValue,
        scopes: Sequence[str],
        allow_http: bool = False,
        monotonic: Monotonic = time.monotonic,
    ) -> None:
        self._http = http
        self._issuer = issuer
        self._client_id = client_id
        self._client_secret = client_secret
        self._scopes = tuple(scopes)
        self._allow_http = allow_http
        self._monotonic = monotonic
        self._lock = asyncio.Lock()
        self._metadata: ProviderMetadata | None = None
        self._metadata_at = 0.0
        self._failed_at: float | None = None
        self._keys: tuple[_SigningKey, ...] = ()
        self._keys_at: float | None = None

    # --- HTTP -------------------------------------------------------------------------------------------

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(
                method,
                url,
                purpose=EgressPurpose.IDENTITY,
                provider_type=PROVIDER_TYPE,
                timeout=TIMEOUT,
                max_response_bytes=MAX_DOCUMENT_BYTES,
                **kwargs,
            )
        except EgressDeniedError:
            raise IdentityProviderUnavailableError("egress denied") from None
        except ResponseTooLargeError:
            raise IdentityProviderUnavailableError("response too large") from None
        except httpx.HTTPError as exc:
            raise IdentityProviderUnavailableError(type(exc).__name__) from None

    async def _get_json(self, url: str) -> dict[str, Any]:
        response = await self._send("GET", url, headers={"Accept": "application/json"})
        if response.status_code != 200:
            raise IdentityProviderUnavailableError(f"status {response.status_code}")
        return _json_object(response)

    # --- discovery --------------------------------------------------------------------------------------

    def _endpoint(self, document: Mapping[str, Any], name: str) -> str:
        value = document.get(name)
        if not isinstance(value, str) or len(value) > 2048:
            raise IdentityProviderUnavailableError(f"discovery has no {name}")
        parts = urlsplit(value)
        schemes = ("https", "http") if self._allow_http else ("https",)
        if parts.scheme not in schemes or not parts.hostname or parts.fragment or parts.username:
            raise IdentityProviderUnavailableError(f"discovery {name} is not an allowed URL")
        return value

    def _parse_metadata(self, document: Mapping[str, Any]) -> ProviderMetadata:
        if document.get("issuer") != self._issuer:
            raise IdentityProviderUnavailableError("discovery issuer does not match OIDC_ISSUER")
        methods = document.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise IdentityProviderUnavailableError("provider does not support PKCE S256")
        response_types = document.get("response_types_supported")
        if isinstance(response_types, list) and "code" not in response_types:
            raise IdentityProviderUnavailableError("provider does not support the code flow")
        return ProviderMetadata(
            issuer=self._issuer,
            authorization_endpoint=self._endpoint(document, "authorization_endpoint"),
            token_endpoint=self._endpoint(document, "token_endpoint"),
            jwks_uri=self._endpoint(document, "jwks_uri"),
        )

    async def metadata(self) -> ProviderMetadata:
        async with self._lock:
            now = self._monotonic()
            if self._metadata is not None and now - self._metadata_at < METADATA_TTL_SECONDS:
                return self._metadata
            if self._failed_at is not None and now - self._failed_at < RETRY_AFTER_FAILURE_SECONDS:
                if self._metadata is not None:
                    return self._metadata  # a stale document is better than refusing every sign-in
                raise IdentityProviderUnavailableError("discovery failed recently")
            try:
                document = await self._get_json(
                    self._issuer.rstrip("/") + "/.well-known/openid-configuration"
                )
                metadata = self._parse_metadata(document)
            except IdentityProviderUnavailableError:
                self._failed_at = now
                if self._metadata is not None:
                    return self._metadata
                raise
            self._metadata, self._metadata_at, self._failed_at = metadata, now, None
            return metadata

    # --- signing keys -----------------------------------------------------------------------------------

    async def _refresh_keys(self, metadata: ProviderMetadata) -> None:
        document = await self._get_json(metadata.jwks_uri)
        raw_keys = document.get("keys")
        if not isinstance(raw_keys, list):
            raise IdentityProviderUnavailableError("no usable signing keys")
        keys = []
        for data in raw_keys[:100]:
            if not isinstance(data, dict) or data.get("use", "sig") != "sig":
                continue
            try:
                jwk = jwt.PyJWK(data)
            except (PyJWTError, ValueError, TypeError):
                continue  # an unsupported or malformed key (an encryption key, an unknown curve): skipped
            if jwk.key_type is None:
                continue
            algorithm = data.get("alg")
            keys.append(
                _SigningKey(
                    key_id=jwk.key_id,
                    key_type=jwk.key_type,
                    algorithm=algorithm if isinstance(algorithm, str) else None,
                    key=jwk.key,
                )
            )
        if not keys:
            raise IdentityProviderUnavailableError("no usable signing keys")
        self._keys = tuple(keys)

    async def _signing_key(self, metadata: ProviderMetadata, key_id: str | None, algorithm: str) -> Any:
        async with self._lock:
            if self._keys_at is None:
                await self._refresh_keys(metadata)
                self._keys_at = self._monotonic()
            key = self._find_key(key_id, algorithm)
            if key is None and self._monotonic() - self._keys_at >= KEYS_REFRESH_SECONDS:
                # The provider may have rotated its keys: one refresh, then give up.
                self._keys_at = self._monotonic()
                await self._refresh_keys(metadata)
                key = self._find_key(key_id, algorithm)
        if key is None:
            raise IdentityTokenInvalidError("unknown signing key")
        return key

    def _find_key(self, key_id: str | None, algorithm: str) -> Any:
        key_type = ALGORITHMS[algorithm]
        candidates = [
            key
            for key in self._keys
            if key.key_type == key_type and (key.algorithm is None or key.algorithm == algorithm)
        ]
        if key_id is not None:
            candidates = [key for key in candidates if key.key_id == key_id]
        elif len(candidates) != 1:
            return None  # without "kid" only an unambiguous key is used
        return candidates[0].key if candidates else None

    # --- the flow ---------------------------------------------------------------------------------------

    async def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str, redirect_uri: str
    ) -> str:
        metadata = await self.metadata()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "scope": " ".join(self._scopes),
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        separator = "&" if urlsplit(metadata.authorization_endpoint).query else "?"
        return f"{metadata.authorization_endpoint}{separator}{query}"

    async def authenticate(
        self, code: SecretValue, *, code_verifier: SecretValue, nonce: str, redirect_uri: str
    ) -> IdentityClaims:
        metadata = await self.metadata()
        id_token = await self._exchange(metadata, code, code_verifier, redirect_uri)
        return await self.verify_id_token(id_token, nonce=nonce)

    async def _exchange(
        self, metadata: ProviderMetadata, code: SecretValue, code_verifier: SecretValue, redirect_uri: str
    ) -> str:
        form = {
            "grant_type": "authorization_code",
            "code": code.reveal(),
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier.reveal(),
        }
        response = await self._send(
            "POST",
            metadata.token_endpoint,
            headers={
                "Authorization": _client_secret_basic(self._client_id, self._client_secret),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            content=urlencode(form).encode("ascii"),
        )
        if response.status_code in (400, 401):
            error = ""
            with contextlib.suppress(IdentityProviderUnavailableError):
                error = str(_json_object(response).get("error", ""))
            # Only a code from RFC 6749 §5.2 is kept; the provider's description is never read.
            raise IdentityExchangeRejectedError(error if error in _REJECTED_ERRORS else "rejected")
        if response.status_code != 200:
            raise IdentityProviderUnavailableError(f"status {response.status_code}")
        id_token = _json_object(response).get("id_token")
        if not isinstance(id_token, str) or not 0 < len(id_token) <= MAX_ID_TOKEN_LENGTH:
            raise IdentityTokenInvalidError("no ID token")
        return id_token

    async def verify_id_token(self, id_token: str, *, nonce: str) -> IdentityClaims:
        try:
            header = jwt.get_unverified_header(id_token)
        except InvalidTokenError:
            raise IdentityTokenInvalidError("malformed") from None
        algorithm = header.get("alg")
        if not isinstance(algorithm, str) or algorithm not in ALGORITHMS:
            raise IdentityTokenInvalidError("algorithm not allowed")
        key_id = header.get("kid")
        if key_id is not None and not isinstance(key_id, str):
            raise IdentityTokenInvalidError("malformed")
        metadata = await self.metadata()
        key = await self._signing_key(metadata, key_id, algorithm)
        try:
            claims = jwt.decode(
                id_token,
                key,
                algorithms=[algorithm],
                audience=self._client_id,
                issuer=self._issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["iss", "sub", "aud", "exp", "iat"]},
            )
        except InvalidTokenError as exc:
            raise IdentityTokenInvalidError(type(exc).__name__) from None
        return self._claims(claims, nonce)

    def _claims(self, claims: Mapping[str, Any], nonce: str) -> IdentityClaims:
        audience = claims.get("aud")
        azp = claims.get("azp")
        if isinstance(audience, list) and len(audience) > 1 and azp is None:
            raise IdentityTokenInvalidError("azp required")
        if azp is not None and azp != self._client_id:
            raise IdentityTokenInvalidError("azp mismatch")
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce.encode(), nonce.encode()):
            raise IdentityTokenInvalidError("nonce mismatch")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not 0 < len(subject) <= MAX_SUBJECT_LENGTH:
            raise IdentityTokenInvalidError("invalid subject")
        email = claims.get("email")
        verified = claims.get("email_verified")
        name = claims.get("name")
        return IdentityClaims(
            issuer=self._issuer,
            subject=subject,
            email=email if isinstance(email, str) and 0 < len(email) <= 320 else None,
            # Some providers send the flag as a string.
            email_verified=verified is True or verified == "true",
            name=(name.strip()[:200] or None) if isinstance(name, str) else None,
        )

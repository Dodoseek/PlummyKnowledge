"""A fake OpenID Connect provider on loopback for the sign-in tests (ADR-026): discovery, JWKS and the token
endpoint, with RSA and EC signing keys. Codes come from :meth:`FakeOidc.authorize`, as the browser would bring
them back; :meth:`FakeOidc.sign` makes arbitrary (also hostile) ID tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from tests.fake_http import ReceivedRequest, Reply

REALM = "/realms/acme"
CLIENT_ID = "plummy-web"
CLIENT_SECRET = "fake-oidc-client-secret:with/odd+chars"
REDIRECT = "https://plummy.example/api/v1/auth/oidc/callback"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def identity_config(port: int) -> str:
    """CONFIG_FILE of an app that reaches the fake on loopback (test environment only)."""
    return f"""
[[network.allowlist]]
name = "fake-oidc"
url = "http://127.0.0.1:{port}"
purposes = ["identity"]
provider_types = ["oidc"]
allowed_cidrs = ["127.0.0.1/32"]
"""


@dataclass
class _Grant:
    claims: dict[str, Any]
    challenge: str
    redirect_uri: str


@dataclass
class FakeOidc:
    port: int = 0
    rsa_key: rsa.RSAPrivateKey = field(default_factory=lambda: rsa.generate_private_key(65537, 2048))
    ec_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )
    rsa_kid: str = "rsa-1"
    ec_kid: str = "ec-1"
    discovery_overrides: dict[str, Any] = field(default_factory=dict)
    jwks_override: dict[str, Any] | None = None
    token_reply: Reply | None = None
    algorithm: str = "RS256"
    grants: dict[str, _Grant] = field(default_factory=dict)
    hits: dict[str, int] = field(default_factory=dict)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def issuer(self) -> str:
        return self.base + REALM

    # --- tokens -----------------------------------------------------------------------------------------

    def claims(self, **overrides: Any) -> dict[str, Any]:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": self.issuer,
            "sub": "user-123",
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "nonce": "nonce-1",
            "email": "ada@example.test",
            "email_verified": True,
            "name": "Ada Lovelace",
        }
        claims.update(overrides)
        return {key: value for key, value in claims.items() if value is not None}

    def sign(self, claims: dict[str, Any], *, algorithm: str | None = None, kid: str | None = "auto") -> str:
        algorithm = algorithm or self.algorithm
        key: Any = self.ec_key if algorithm.startswith("ES") else self.rsa_key
        headers = {}
        if kid == "auto":
            headers["kid"] = self.ec_kid if algorithm.startswith("ES") else self.rsa_kid
        elif kid is not None:
            headers["kid"] = kid
        return jwt.encode(claims, key, algorithm=algorithm, headers=headers)

    def unsigned(self, claims: dict[str, Any]) -> str:
        """``alg: none``."""
        header = b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        return f"{header}.{b64url(json.dumps(claims).encode())}."

    def hmac_with_public_key(self, claims: dict[str, Any]) -> str:
        """The algorithm-confusion attack: HS256 keyed with the provider's public RSA key."""
        from cryptography.hazmat.primitives import serialization

        public = self.rsa_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        header = b64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": self.rsa_kid}).encode())
        payload = b64url(json.dumps(claims).encode())
        signature = hmac.new(public, f"{header}.{payload}".encode(), hashlib.sha256).digest()
        return f"{header}.{payload}.{b64url(signature)}"

    def jwks(self) -> dict[str, Any]:
        rsa_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.rsa_key.public_key()))
        ec_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.ec_key.public_key()))
        return {
            "keys": [
                {**rsa_jwk, "kid": self.rsa_kid, "use": "sig"},
                {**ec_jwk, "kid": self.ec_kid, "use": "sig"},
            ]
        }

    # --- the browser leg --------------------------------------------------------------------------------

    def authorize(self, url: str, **claims: Any) -> str:
        """What the provider does when the user signs in: checks the request and returns a code."""
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == self.issuer + "/auth"
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        assert query["response_type"] == "code"
        assert query["client_id"] == CLIENT_ID
        assert query["code_challenge_method"] == "S256"
        assert "openid" in query["scope"].split()
        code = secrets.token_urlsafe(24)
        self.grants[code] = _Grant(
            claims=self.claims(nonce=query["nonce"], **claims),
            challenge=query["code_challenge"],
            redirect_uri=query["redirect_uri"],
        )
        return code

    # --- HTTP -------------------------------------------------------------------------------------------

    def handle(self, request: ReceivedRequest) -> Reply:
        path = urlsplit(request.target).path
        self.hits[path] = self.hits.get(path, 0) + 1
        if request.method == "GET" and path == REALM + "/.well-known/openid-configuration":
            return Reply.json(
                {
                    "issuer": self.issuer,
                    "authorization_endpoint": self.issuer + "/auth",
                    "token_endpoint": self.issuer + "/token",
                    "jwks_uri": self.issuer + "/certs",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    **self.discovery_overrides,
                }
            )
        if request.method == "GET" and path == REALM + "/certs":
            return Reply.json(self.jwks_override if self.jwks_override is not None else self.jwks())
        if request.method == "POST" and path == REALM + "/token":
            return self._token(request)
        return Reply.json({"error": "not_found"}, status=404)

    def _token(self, request: ReceivedRequest) -> Reply:
        if self.token_reply is not None:
            return self.token_reply
        expected = "Basic " + base64.b64encode(
            b"plummy-web:fake-oidc-client-secret%3Awith%2Fodd%2Bchars"
        ).decode("ascii")
        if request.headers.get("authorization") != expected:
            return Reply.json({"error": "invalid_client"}, status=401)
        form = {key: values[0] for key, values in parse_qs(request.body.decode()).items()}
        grant = self.grants.pop(form.get("code", ""), None)
        if grant is None or form.get("grant_type") != "authorization_code":
            return Reply.json({"error": "invalid_grant", "error_description": "secret detail"}, status=400)
        challenge = b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
        if challenge != grant.challenge or form.get("redirect_uri") != grant.redirect_uri:
            return Reply.json({"error": "invalid_grant"}, status=400)
        return Reply.json(
            {
                "access_token": "fake-oidc-access-token",
                "refresh_token": "fake-oidc-refresh-token",
                "token_type": "Bearer",
                "id_token": self.sign(grant.claims),
            }
        )

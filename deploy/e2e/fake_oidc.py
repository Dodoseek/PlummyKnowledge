"""Fake OpenID Connect provider for the end-to-end tests of the sign-in (compose.e2e.yaml, ADR-026). Test
infrastructure only.

Standard library only, no network access. The backend reaches it as ``OIDC_ISSUER`` through the allowlist of
``deploy/e2e/plummy.toml``; the browser opens its sign-in page by name, like a user at the corporate IdP:

- ``GET /.well-known/openid-configuration`` and ``GET /jwks``: discovery and the public signing key. The RSA key
  is generated at start (pure Python, nothing stored or committed) and ID tokens are signed with ``RS256``;
- ``GET /authorize`` checks the request (client ID, exact redirect URI, ``code`` + S256 PKCE, ``openid`` scope,
  ``state``, ``nonce``) and shows a form: the test chooses the email, whether it is verified, or denies;
- ``POST /authorize`` answers ``302`` to the redirect URI with a one-time code (or ``error=access_denied``);
- ``POST /token`` exchanges the code once (client secret by HTTP Basic, redirect URI and PKCE verifier checked)
  for an access token and an ID token with ``iss``, ``aud``, ``sub``, ``email``, ``email_verified``, ``nonce``;
- ``GET /_control/tokens`` lists every code and token it issued, so a test can prove none reached the browser.

The subject is derived from the email: the same email signs in as the same identity on every run.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

ISSUER = os.environ.get("FAKE_OIDC_ISSUER", "http://fake-oidc:8080")
CLIENT_ID = os.environ.get("FAKE_OIDC_CLIENT_ID", "plummy-e2e")
CLIENT_SECRET = os.environ.get("FAKE_OIDC_CLIENT_SECRET", "")
REDIRECT_URI = os.environ.get("FAKE_OIDC_REDIRECT_URI", "http://localhost:5173/api/v1/auth/oidc/callback")
KEY_ID = "e2e-" + secrets.token_hex(4)
MAX_BODY = 64 * 1024
# DER prefix of a SHA-256 DigestInfo (RFC 8017 §9.2): what PKCS #1 v1.5 signs before the hash.
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


# --- RSA key and RS256, pure Python (test signing only) ----------------------------------------------------


def _probable_prime(bits: int) -> int:
    small = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47)
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if any(candidate % p == 0 for p in small):
            continue
        d, r = candidate - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for _ in range(40):  # Miller-Rabin
            x = pow(secrets.randbelow(candidate - 3) + 2, d, candidate)
            if x in (1, candidate - 1):
                continue
            for _ in range(r - 1):
                x = pow(x, 2, candidate)
                if x == candidate - 1:
                    break
            else:
                break
        else:
            return candidate


def _rsa_key(bits: int = 2048) -> tuple[int, int, int]:
    e = 65537
    while True:
        p, q = _probable_prime(bits // 2), _probable_prime(bits // 2)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e != 0 and (p * q).bit_length() == bits:
            return p * q, e, pow(e, -1, phi)


N, E, D = _rsa_key()
MODULUS_BYTES = (N.bit_length() + 7) // 8


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_b64(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def _sign_rs256(message: bytes) -> bytes:
    digest = SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    padded = b"\x00\x01" + b"\xff" * (MODULUS_BYTES - len(digest) - 3) + b"\x00" + digest
    return pow(int.from_bytes(padded, "big"), D, N).to_bytes(MODULUS_BYTES, "big")


def _id_token(claims: dict[str, Any]) -> str:
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT", "kid": KEY_ID}).encode())
    payload = _b64(json.dumps(claims).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    return f"{header}.{payload}.{_b64(_sign_rs256(signing_input))}"


# --- state -------------------------------------------------------------------------------------------------

_lock = threading.Lock()
_codes: dict[str, dict[str, Any]] = {}  # code -> challenge, redirect URI, nonce and the chosen identity
_issued: list[str] = []


def _challenge(verifier: str) -> str:
    return _b64(hashlib.sha256(verifier.encode()).digest())


def _subject(email: str) -> str:
    return "e2e-" + hashlib.sha256(email.lower().encode()).hexdigest()[:24]


SIGN_IN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>E2E identity provider</title></head>
<body>
<h1>E2E identity provider</h1>
<p>Sign in to PlummyKnowledge (test provider).</p>
<form method="post" action="/authorize">
{hidden}
<p><label>Email <input type="email" name="email" required></label></p>
<p><label><input type="checkbox" name="email_verified" value="true" checked> Email verified</label></p>
<p><button type="submit" name="action" value="approve">Continue</button>
<button type="submit" name="action" value="deny" formnovalidate>Deny</button></p>
</form>
</body></html>
"""

FORWARDED = ("redirect_uri", "state", "nonce", "code_challenge")


class Handler(BaseHTTPRequestHandler):
    server_version = "fake-oidc"

    def log_message(self, format: str, *args: Any) -> None:
        return  # quiet: request lines would carry codes and tokens

    def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode(), {"Content-Type": "application/json"})

    def _form(self) -> dict[str, str]:
        length = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
        body = self.rfile.read(length).decode()
        return {key: values[0] for key, values in parse_qs(body).items()}

    def _redirect(self, params: dict[str, str]) -> None:
        self._send(302, headers={"Location": f"{REDIRECT_URI}?{urlencode(params)}"})

    # --- endpoints ------------------------------------------------------------------------------------------

    def _discovery(self) -> None:
        self._json(
            200,
            {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_basic"],
                "scopes_supported": ["openid", "email", "profile"],
            },
        )

    def _jwks(self) -> None:
        key = {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": KEY_ID, "n": _int_b64(N), "e": _int_b64(E)}
        self._json(200, {"keys": [key]})

    def _authorize_page(self, query: dict[str, str]) -> None:
        valid = (
            query.get("client_id") == CLIENT_ID
            and query.get("redirect_uri") == REDIRECT_URI
            and query.get("response_type") == "code"
            and query.get("code_challenge_method") == "S256"
            and "openid" in query.get("scope", "").split()
            and all(query.get(name) for name in ("state", "nonce", "code_challenge"))
        )
        if not valid:
            self._send(400, b"invalid authorization request", {"Content-Type": "text/plain"})
            return
        hidden = "\n".join(
            f'<input type="hidden" name="{name}" value="{html.escape(query[name], quote=True)}">'
            for name in FORWARDED
        )
        self._send(200, SIGN_IN_PAGE.format(hidden=hidden).encode(), {"Content-Type": "text/html; charset=utf-8"})

    def _authorize_submit(self) -> None:
        form = self._form()
        if form.get("redirect_uri") != REDIRECT_URI or not all(form.get(name) for name in FORWARDED):
            self._send(400, b"invalid form", {"Content-Type": "text/plain"})
            return
        if form.get("action") == "deny":
            self._redirect({"error": "access_denied", "state": form["state"]})
            return
        email = form.get("email", "").strip()
        if not email:
            self._send(400, b"email required", {"Content-Type": "text/plain"})
            return
        code = "e2e-code-" + secrets.token_urlsafe(24)
        with _lock:
            _codes[code] = {
                "challenge": form["code_challenge"],
                "nonce": form["nonce"],
                "email": email,
                "email_verified": form.get("email_verified") == "true",
            }
            _issued.append(code)
        self._redirect({"code": code, "state": form["state"]})

    def _client_authenticated(self) -> bool:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            client_id, _, secret = base64.b64decode(header[6:]).decode().partition(":")
        except ValueError:
            return False
        return secrets.compare_digest(unquote(client_id), CLIENT_ID) and secrets.compare_digest(
            unquote(secret), CLIENT_SECRET
        )

    def _token(self) -> None:
        if not CLIENT_SECRET or not self._client_authenticated():
            self._json(401, {"error": "invalid_client"})
            return
        form = self._form()
        with _lock:
            grant = _codes.pop(form.get("code", ""), None)  # one use only
        if (
            form.get("grant_type") != "authorization_code"
            or grant is None
            or form.get("redirect_uri") != REDIRECT_URI
            or _challenge(form.get("code_verifier", "")) != grant["challenge"]
        ):
            self._json(400, {"error": "invalid_grant"})
            return
        now = int(time.time())
        email = grant["email"]
        id_token = _id_token(
            {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "azp": CLIENT_ID,
                "sub": _subject(email),
                "email": email,
                "email_verified": grant["email_verified"],
                "name": email.split("@")[0].replace(".", " ").title(),
                "nonce": grant["nonce"],
                "iat": now,
                "exp": now + 300,
            }
        )
        access = "e2e-oidc-access-" + secrets.token_urlsafe(16)
        with _lock:
            _issued.extend([access, id_token])
        self._json(200, {"access_token": access, "token_type": "Bearer", "expires_in": 300, "id_token": id_token})

    # --- routing --------------------------------------------------------------------------------------------

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        if url.path == "/health":
            self._json(200, {"status": "ok"})
        elif url.path == "/.well-known/openid-configuration":
            self._discovery()
        elif url.path == "/jwks":
            self._jwks()
        elif url.path == "/authorize":
            self._authorize_page(query)
        elif url.path == "/_control/tokens":
            with _lock:
                self._json(200, {"tokens": list(_issued)})
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/authorize":
            self._authorize_submit()
        elif path == "/token":
            self._token()
        else:
            self._json(404, {"error": "not_found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104 - container network only

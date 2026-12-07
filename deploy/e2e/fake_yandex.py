"""Fake Yandex ID and Yandex Disk REST API for the end-to-end tests (compose.e2e.yaml, ADR-040). Test
infrastructure only.

Standard library only, no network access. The backend reaches it through ``[connectors.yandex_disk]`` and the
allowlist of ``deploy/e2e/plummy.toml``; the browser opens its consent page in a new tab, which approves at once:

- ``GET /authorize`` checks the request (client ID, the fixed code page as the redirect URI, ``code`` + S256
  PKCE, the Disk rights and a ``device_id``) and answers ``302`` to that page with a one-time code — an app
  for API access never returns to the application (ADR-040 §1a);
- ``GET /verification_code`` shows the code, which the user pastes into the source card;
- ``POST /token`` exchanges a code (client secret, PKCE verifier and the same ``device_id`` checked) or a
  refresh token, which it replaces; ``POST /revoke_token`` revokes every token of the device, as Yandex does;
- ``GET /v1/disk`` (account and ``revision``), ``/v1/disk/resources`` and ``/v1/disk/resources/download``
  serve a fixed Disk: the folder ``Contracts`` (``nda.md``, ``terms.txt``) and ``outside.txt`` in the root; a
  download link points at ``/download/{key}`` on this origin and wants the same OAuth token;
- ``POST /_control/remove`` with ``{"name": …}`` deletes a file as if on the Disk (the ``revision`` changes);
  ``GET /_control/tokens`` lists every token it issued and ``GET /_control/revoked`` the devices revoked, so a
  test can prove none reached the browser and the disconnect revoked the grant at Yandex.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

CLIENT_ID = os.environ.get("FAKE_YANDEX_CLIENT_ID", "e2e00000000000000000000000000e2e")
CLIENT_SECRET = os.environ.get("FAKE_YANDEX_CLIENT_SECRET", "")
# The page of Yandex that shows the code to an app for API access: its redirect URI cannot be changed.
REDIRECT_URI = os.environ.get("FAKE_YANDEX_REDIRECT_URI", "http://fake-yandex:8080/verification_code")
ROOT = "disk:/"
MAX_BODY = 64 * 1024

NDA = b"""# Mutual NDA

The confidentiality code of the NDA is Kestrava-4417. It applies for three years.
"""
TERMS = b"Terms: invoices are due within 30 days.\n"
OUTSIDE = b"Outside the synced folder: Brannoch-6620.\n"

_lock = threading.Lock()
_codes: dict[str, tuple[str, str]] = {}  # code -> (PKCE challenge, device)
_refresh: dict[str, str] = {}  # refresh token -> device
_access: dict[str, str] = {}  # access token -> device
_issued: list[str] = []
_revoked: list[str] = []
_resources: dict[str, dict[str, Any]] = {}
_contents: dict[str, bytes] = {}  # resource_id -> content
_links: dict[str, str] = {}  # download key -> resource_id
_revision = [1000]


def _put(path: str, name: str, content: bytes | None = None) -> None:
    resource_id = "1130000001:" + hashlib.sha256(path.encode()).hexdigest()[:32]
    resource: dict[str, Any] = {
        "type": "dir" if content is None else "file",
        "name": name,
        "path": path,
        "resource_id": resource_id,
        "created": "2026-12-01T10:00:00+00:00",
        "modified": "2026-12-01T10:00:00+00:00",
    }
    if content is not None:
        _contents[resource_id] = content
        resource.update(
            size=len(content),
            mime_type="text/plain",
            media_type="document",
            md5=hashlib.md5(content).hexdigest(),  # noqa: S324 - what Yandex reports
            sha256=hashlib.sha256(content).hexdigest(),
        )
    _resources[path] = resource
    _revision[0] += 1


_put(ROOT, "disk")
_put("disk:/Contracts", "Contracts")
_put("disk:/Contracts/nda.md", "nda.md", NDA)
_put("disk:/Contracts/terms.txt", "terms.txt", TERMS)
_put("disk:/outside.txt", "outside.txt", OUTSIDE)


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _tokens(device: str) -> dict[str, Any]:
    access = "y0_e2e-access-" + secrets.token_urlsafe(16)
    refresh = "1:e2e-refresh-" + secrets.token_urlsafe(24)
    _access[access] = device
    _refresh[refresh] = device
    _issued.extend([access, refresh])
    # No ``scope``: Yandex sends it only when fewer rights were granted than requested.
    return {"token_type": "bearer", "access_token": access, "refresh_token": refresh, "expires_in": 31536000}


def _children(path: str) -> list[dict[str, Any]]:
    prefix = path if path.endswith("/") else path + "/"
    children = [
        resource
        for current, resource in _resources.items()
        if current != path and current.startswith(prefix) and "/" not in current[len(prefix) :]
    ]
    return sorted(children, key=lambda resource: (resource["type"] != "dir", resource["name"]))


class Handler(BaseHTTPRequestHandler):
    server_version = "fake-yandex"

    def log_message(self, format: str, *args: Any) -> None:
        return  # quiet: request lines would carry codes and paths

    def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode(), {"Content-Type": "application/json"})

    def _error(self, status: int, error: str) -> None:
        self._json(status, {"message": "Error.", "description": error, "error": error})

    def _form(self) -> dict[str, str]:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(length, MAX_BODY)).decode()
        return {key: values[0] for key, values in parse_qs(body).items()}

    # --- Yandex ID ----------------------------------------------------------------------------------------

    def _authorize(self, query: dict[str, str]) -> None:
        valid = (
            query.get("client_id") == CLIENT_ID
            and query.get("redirect_uri") == REDIRECT_URI
            and query.get("response_type") == "code"
            and query.get("code_challenge_method") == "S256"
            and "cloud_api:disk.read" in query.get("scope", "").split()
            and query.get("device_id")
            and query.get("state")
            and query.get("code_challenge")
        )
        if not valid:
            self._send(400, b"invalid authorization request", {"Content-Type": "text/plain"})
            return
        code = f"{secrets.randbelow(10**7):07d}"
        with _lock:
            _codes[code] = (query["code_challenge"], query["device_id"])
        location = query["redirect_uri"] + "?" + urlencode({"code": code})
        self._send(302, headers={"Location": location, "Cache-Control": "no-store"})

    def _verification_code(self, query: dict[str, str]) -> None:
        code = query.get("code", "")
        if not (len(code) == 7 and code.isdigit()):
            self._send(400, b"no code", {"Content-Type": "text/plain"})
            return
        page = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Confirmation code</title>"
            "</head><body><h1>Confirmation code</h1><p>Copy the code and paste it into the application:</p>"
            f"<p><output data-testid='verification-code'>{code}</output></p></body></html>"
        )
        self._send(
            200,
            page.encode(),
            {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"},
        )

    def _client_ok(self, form: dict[str, str]) -> bool:
        return (
            CLIENT_SECRET != ""
            and form.get("client_id") == CLIENT_ID
            and form.get("client_secret") == CLIENT_SECRET
        )

    def _token(self) -> None:
        form = self._form()
        if not self._client_ok(form):
            self._json(400, {"error": "invalid_client"})
            return
        with _lock:
            if form.get("grant_type") == "authorization_code":
                issued = _codes.pop(form.get("code", ""), None)
                if (
                    issued is None
                    or _challenge(form.get("code_verifier", "")) != issued[0]
                    or form.get("device_id") != issued[1]
                ):
                    self._json(400, {"error": "invalid_grant"})
                    return
                self._json(200, _tokens(issued[1]))
                return
            if form.get("grant_type") == "refresh_token":
                device = _refresh.pop(form.get("refresh_token", ""), None)  # replaced on every refresh
                if device is None:
                    self._json(400, {"error": "invalid_grant"})
                    return
                self._json(200, _tokens(device))
                return
        self._json(400, {"error": "unsupported_grant_type"})

    def _revoke(self) -> None:
        form = self._form()
        if not self._client_ok(form):
            self._json(400, {"error": "invalid_client"})
            return
        with _lock:
            device = _access.get(form.get("access_token", ""))
            if device is not None:
                for tokens in (_access, _refresh):
                    for value in [value for value, owner in tokens.items() if owner == device]:
                        del tokens[value]
                _revoked.append(device)
        self._json(200, {"status": "ok"})

    # --- Disk REST API ------------------------------------------------------------------------------------

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return header.startswith("OAuth ") and header[6:] in _access

    def _resource(self, query: dict[str, str]) -> None:
        path = query.get("path", "")
        resource = _resources.get(path)
        if resource is None:
            self._error(404, "DiskNotFoundError")
            return
        body = dict(resource)
        if resource["type"] == "dir":
            limit, offset = int(query.get("limit", "20")), int(query.get("offset", "0"))
            children = _children(path)
            body["_embedded"] = {
                "items": [dict(child) for child in children[offset : offset + limit]],
                "path": path,
                "limit": limit,
                "offset": offset,
                "total": len(children),
            }
        self._json(200, body)

    def _download_link(self, query: dict[str, str]) -> None:
        resource = _resources.get(query.get("path", ""))
        if resource is None or resource["type"] != "file":
            self._error(404, "DiskNotFoundError")
            return
        key = secrets.token_urlsafe(12)
        _links[key] = resource["resource_id"]
        host = self.headers.get("Host", "fake-yandex:8080")
        href = f"http://{host}/download/{key}?uid=1&disposition=attachment"
        self._json(200, {"href": href, "method": "GET", "templated": False})

    def _api(self, path: str, query: dict[str, str]) -> None:
        if path in ("", "/"):
            user = {"login": "e2e-disk", "display_name": "E2E Disk Bot"}
            self._json(
                200, {"total_space": 10 * 2**30, "used_space": 2**20, "user": user, "revision": _revision[0]}
            )
        elif path == "/resources":
            self._resource(query)
        elif path == "/resources/download":
            self._download_link(query)
        else:
            self._error(404, "NotFoundError")

    def _download(self, key: str) -> None:
        resource_id = _links.pop(key, None)
        if resource_id is None:
            self._error(404, "DiskNotFoundError")
            return
        self._send(200, _contents.get(resource_id, b""), {"Content-Type": "application/octet-stream"})

    # --- test control -------------------------------------------------------------------------------------

    def _remove(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            name = str(json.loads(self.rfile.read(min(length, MAX_BODY)) or b"{}").get("name", ""))
        except ValueError:
            name = ""
        with _lock:
            path = next((key for key, item in _resources.items() if item["name"] == name), None)
            if path is None or path == ROOT:
                self._json(404, {"error": "unknown file"})
                return
            resource = _resources.pop(path)
            _contents.pop(resource["resource_id"], None)
            _revision[0] += 1
        self._json(200, {"removed": name})

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        if parts.path == "/health":
            self._json(200, {"status": "ok"})
        elif parts.path == "/authorize":
            self._authorize(query)
        elif parts.path == "/verification_code":
            self._verification_code(query)
        elif parts.path == "/_control/tokens":
            with _lock:
                self._json(200, {"tokens": list(_issued)})
        elif parts.path == "/_control/revoked":
            with _lock:
                self._json(200, {"devices": list(_revoked), "live_tokens": len(_access) + len(_refresh)})
        elif parts.path == "/v1/disk" or parts.path.startswith("/v1/disk/"):
            with _lock:
                if not self._authorized():
                    self._error(401, "UnauthorizedError")
                else:
                    self._api(parts.path.removeprefix("/v1/disk"), query)
        elif parts.path.startswith("/download/"):
            with _lock:
                if not self._authorized():  # the documentation asks for the same OAuth token here
                    self._error(401, "UnauthorizedError")
                else:
                    self._download(parts.path.removeprefix("/download/"))
        else:
            self._error(404, "NotFoundError")

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/token":
            self._token()
        elif path == "/revoke_token":
            self._revoke()
        elif path == "/_control/remove":
            self._remove()
        else:
            self._error(404, "NotFoundError")


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)  # noqa: S104 - inside the e2e network only
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()

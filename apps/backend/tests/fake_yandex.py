"""A fake Yandex ID and Yandex Disk REST API for tests (ADR-040 §9), served by ``tests.fake_http.serve`` on
loopback.

It behaves like the real one where security depends on it: the client secret is checked, an authorization
code works once and only with the PKCE verifier of its challenge (S256), a refresh token is replaced on every
refresh and the old one dies, a dead refresh token is refused with ``invalid_grant``, only device-bound tokens
can be revoked (``unsupported_token_type`` otherwise) and revoking one kills its refresh token too. The Disk
is addressed by path; files keep their ``resource_id`` across renames and moves; every change bumps the Disk
``revision``; a download link is a short-lived URL on the fake's own origin (or ``link_base``). Tests read
what it received to prove what was (not) sent.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import secrets
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

from tests.fake_http import ReceivedRequest, Reply

CLIENT_ID = "0123456789abcdef0123456789abcdef"
CLIENT_SECRET = "test-yandex-client-secret"
ROOT = "disk:/"
_ids = itertools.count(1)


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


@dataclass
class _Code:
    challenge: str
    client_id: str
    device_id: str | None


def _error(status: int, error: str) -> Reply:
    return Reply.json({"message": "Ошибка.", "description": error, "error": error}, status=status)


@dataclass
class FakeYandex:
    granted_scope: str | None = None  # ``scope`` of the token answer: only when fewer rights were granted
    issue_refresh_token: bool = True
    report_revision: bool = True  # the undocumented ``revision`` of ``GET /v1/disk``
    report_resource_id: bool = True
    user: dict[str, str] = field(default_factory=lambda: {"login": "disk-bot", "display_name": "Disk Bot"})
    codes: dict[str, _Code] = field(default_factory=dict)
    refresh_tokens: dict[str, str | None] = field(default_factory=dict)  # refresh token -> device
    access_tokens: dict[str, str | None] = field(default_factory=dict)  # access token -> device
    token_requests: list[dict[str, str]] = field(default_factory=list)
    revoke_requests: list[dict[str, str]] = field(default_factory=list)
    token_status: int | None = None  # force an answer of the token endpoint
    api_failures: list[Reply] = field(default_factory=list)  # answered first, one per Disk API request
    resources: dict[str, dict[str, Any]] = field(default_factory=dict)  # path -> resource
    contents: dict[str, bytes] = field(default_factory=dict)  # resource_id -> content
    links: dict[str, str] = field(default_factory=dict)  # download key -> resource_id
    revision: int = 1000
    page_size: int | None = None  # overrides ``limit`` of listings
    link_base: str | None = None  # base URL of download links (default: the request's own origin)
    download_redirect: str | None = None  # the download link answers 302 to this base URL

    def __post_init__(self) -> None:
        self.resources[ROOT] = {
            "type": "dir",
            "name": "disk",
            "path": ROOT,
            "resource_id": "1130000001:root",
            "created": "2026-12-01T10:00:00+00:00",
            "modified": "2026-12-01T10:00:00+00:00",
        }

    # --- the Disk -------------------------------------------------------------------------------------------

    @staticmethod
    def _join(parent: str, name: str) -> str:
        return f"{parent}{name}" if parent.endswith("/") else f"{parent}/{name}"

    def folder(self, name: str, *, parent: str = ROOT) -> str:
        path = self._join(parent, name)
        assert parent in self.resources
        assert path not in self.resources
        self.resources[path] = {
            "type": "dir",
            "name": name,
            "path": path,
            "resource_id": f"1130000001:{secrets.token_hex(16)}",
            "created": "2026-12-01T10:00:00+00:00",
            "modified": "2026-12-01T10:00:00+00:00",
        }
        self.revision += 1
        return path

    def file(self, name: str, content: bytes, *, parent: str = ROOT, mime_type: str = "text/plain") -> str:
        path = self._join(parent, name)
        assert parent in self.resources
        assert path not in self.resources
        resource_id = f"1130000001:{secrets.token_hex(16)}{next(_ids)}"
        self.resources[path] = {
            "type": "file",
            "name": name,
            "path": path,
            "resource_id": resource_id,
            "mime_type": mime_type,
            "media_type": "document",
            "created": "2026-12-01T10:00:00+00:00",
            "modified": "2026-12-01T10:00:00+00:00",
        }
        self.set_content(path, content)
        return path

    def set_content(self, path: str, content: bytes) -> None:
        resource = self.resources[path]
        self.contents[resource["resource_id"]] = content
        resource["size"] = len(content)
        resource["md5"] = hashlib.md5(content).hexdigest()  # noqa: S324 - what Yandex reports
        resource["sha256"] = hashlib.sha256(content).hexdigest()
        resource["modified"] = f"2026-12-0{min(9, 2 + self.revision % 7)}T10:00:00+00:00"
        self.revision += 1

    def move(self, path: str, new_path: str) -> None:
        """Renames or moves a resource and everything under it; resource IDs stay."""
        for current in sorted(self.resources):
            if current == path or current.startswith(path + "/"):
                resource = self.resources.pop(current)
                moved = new_path + current[len(path) :]
                resource["path"] = moved
                resource["name"] = moved.rstrip("/").rsplit("/", 1)[-1]
                self.resources[moved] = resource
        self.revision += 1

    def delete(self, path: str) -> None:
        """Moves a resource and everything under it to the trash (out of ``/resources``)."""
        for current in [p for p in self.resources if p == path or p.startswith(path + "/")]:
            resource = self.resources.pop(current)
            self.contents.pop(resource["resource_id"], None)
        self.revision += 1

    def resource_id(self, path: str) -> str:
        return str(self.resources[path]["resource_id"])

    # --- Yandex ID ------------------------------------------------------------------------------------------

    def authorize(self, authorization_url: str) -> tuple[str, str]:
        """What the sign-in and consent pages do: check the request and return ``(code, state)``."""
        query = {key: values[0] for key, values in parse_qs(urlsplit(authorization_url).query).items()}
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        assert "cloud_api:disk.read" in query["scope"].split()
        code = f"{next(_ids):07d}"
        self.codes[code] = _Code(query["code_challenge"], query["client_id"], query.get("device_id"))
        return code, query["state"]

    @staticmethod
    def _form(request: ReceivedRequest) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(request.body.decode()).items()}

    def _tokens(self, device: str | None) -> Reply:
        access = "y0_access-" + secrets.token_urlsafe(16)
        self.access_tokens[access] = device
        body: dict[str, Any] = {"token_type": "bearer", "access_token": access, "expires_in": 31536000}
        if self.issue_refresh_token:
            refresh = "1:refresh-" + secrets.token_urlsafe(24)
            self.refresh_tokens[refresh] = device
            body["refresh_token"] = refresh
        if self.granted_scope is not None:
            body["scope"] = self.granted_scope
        return Reply.json(body)

    def _client_ok(self, form: dict[str, str]) -> bool:
        return form.get("client_id") == CLIENT_ID and form.get("client_secret") == CLIENT_SECRET

    def _token(self, request: ReceivedRequest) -> Reply:
        form = self._form(request)
        self.token_requests.append(form)
        if self.token_status is not None:
            return Reply.json({"error": "server_error"}, status=self.token_status)
        if not self._client_ok(form):
            return Reply.json(
                {"error": "invalid_client", "error_description": "Client not found"}, status=400
            )
        if form.get("grant_type") == "authorization_code":
            issued = self.codes.pop(form.get("code", ""), None)
            if issued is None or _challenge(form.get("code_verifier", "")) != issued.challenge:
                return Reply.json(
                    {"error": "invalid_grant", "error_description": "Code has expired"}, status=400
                )
            if form.get("device_id") != issued.device_id:
                return Reply.json({"error": "invalid_grant"}, status=400)
            return self._tokens(issued.device_id)
        if form.get("grant_type") == "refresh_token":
            token = form.get("refresh_token", "")
            if token not in self.refresh_tokens:
                return Reply.json(
                    {"error": "invalid_grant", "error_description": "expired_token"}, status=400
                )
            device = self.refresh_tokens.pop(token)  # a new refresh token replaces the old one
            return self._tokens(device)
        return Reply.json({"error": "unsupported_grant_type"}, status=400)

    def _revoke(self, request: ReceivedRequest) -> Reply:
        form = self._form(request)
        self.revoke_requests.append(form)
        if not self._client_ok(form):
            return Reply.json({"error": "invalid_client"}, status=400)
        token = form.get("access_token", "")
        if token not in self.access_tokens:
            return Reply.json({"status": "ok"})  # already invalid
        device = self.access_tokens[token]
        if device is None:
            return Reply.json({"error": "unsupported_token_type"}, status=400)
        for tokens in (self.access_tokens, self.refresh_tokens):
            for value in [value for value, owner in tokens.items() if owner == device]:
                del tokens[value]
        return Reply.json({"status": "ok"})

    def revoke_all(self) -> None:
        """What the user does in Yandex ID ("sign out everywhere"): every token dies."""
        self.refresh_tokens.clear()
        self.access_tokens.clear()

    # --- Disk REST API --------------------------------------------------------------------------------------

    def _authorized(self, request: ReceivedRequest) -> bool:
        header = request.headers.get("authorization", "")
        return header.startswith("OAuth ") and header[6:] in self.access_tokens

    def _public(self, resource: dict[str, Any]) -> dict[str, Any]:
        public = dict(resource)
        if not self.report_resource_id:
            public.pop("resource_id", None)
        return public

    def _children(self, path: str) -> list[dict[str, Any]]:
        prefix = path if path.endswith("/") else path + "/"
        children = [
            resource
            for current, resource in self.resources.items()
            if current != path and current.startswith(prefix) and "/" not in current[len(prefix) :]
        ]
        # folders first, then files, by name (as the Disk lists them)
        return sorted(children, key=lambda resource: (resource["type"] != "dir", resource["name"]))

    def _resource(self, query: dict[str, str]) -> Reply:
        path = query.get("path", "")
        resource = self.resources.get(path)
        if resource is None:
            return _error(404, "DiskNotFoundError")
        body = self._public(resource)
        if resource["type"] == "dir":
            limit = self.page_size or int(query.get("limit", "20"))
            offset = int(query.get("offset", "0"))
            children = self._children(path)
            body["_embedded"] = {
                "items": [self._public(child) for child in children[offset : offset + limit]],
                "path": path,
                "limit": limit,
                "offset": offset,
                "sort": query.get("sort", ""),
                "total": len(children),
            }
        return Reply.json(body)

    def _download_link(self, request: ReceivedRequest, query: dict[str, str]) -> Reply:
        resource = self.resources.get(query.get("path", ""))
        if resource is None or resource["type"] != "file":
            return _error(404, "DiskNotFoundError")
        key = secrets.token_urlsafe(12)
        self.links[key] = resource["resource_id"]
        base = self.link_base or f"http://{request.headers['host']}"
        href = f"{base}/download/{key}?uid=1&filename={resource['name']}&disposition=attachment"
        return Reply.json({"href": href, "method": "GET", "templated": False})

    def _download(self, request: ReceivedRequest, key: str) -> Reply:
        if not self._authorized(request):  # the documentation asks for the same OAuth token here
            return _error(401, "UnauthorizedError")
        resource_id = self.links.pop(key, None)
        if resource_id is None:
            return _error(404, "DiskNotFoundError")
        if self.download_redirect is not None:
            return Reply(302, {"Location": f"{self.download_redirect}/storage/{resource_id}?sign=x"})
        return Reply(200, {"Content-Type": "application/octet-stream"}, self.contents.get(resource_id, b""))

    def _api(self, request: ReceivedRequest, path: str, query: dict[str, str]) -> Reply:
        if not self._authorized(request):
            return _error(401, "UnauthorizedError")
        if self.api_failures:
            return self.api_failures.pop(0)
        if path in ("", "/"):
            disk: dict[str, Any] = {
                "total_space": 10 * 2**30,
                "used_space": 2**20,
                "trash_size": 0,
                "system_folders": {"downloads": "disk:/Загрузки/"},
                "user": self.user,
            }
            if self.report_revision:
                disk["revision"] = self.revision
            return Reply.json(disk)
        if path == "/resources":
            return self._resource(query)
        if path == "/resources/download":
            return self._download_link(request, query)
        return _error(404, "NotFoundError")

    def handle(self, request: ReceivedRequest) -> Reply:
        parts = urlsplit(request.target)
        path = parts.path
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        if request.method == "POST" and path == "/token":
            return self._token(request)
        if request.method == "POST" and path == "/revoke_token":
            return self._revoke(request)
        if request.method == "GET" and (path == "/v1/disk" or path.startswith("/v1/disk/")):
            return self._api(request, path.removeprefix("/v1/disk"), query)
        if request.method == "GET" and path.startswith("/download/"):
            return self._download(request, path.removeprefix("/download/"))
        return _error(404, "NotFoundError")


def connector_config(port: int) -> str:
    """CONFIG_FILE of an app that talks to the fake on loopback (test environment only)."""
    base = f"http://127.0.0.1:{port}"
    return f"""
[[network.allowlist]]
name = "fake-yandex"
url = "{base}"
purposes = ["connector"]
provider_types = ["yandex_disk"]
allowed_cidrs = ["127.0.0.1/32"]

[connectors.yandex_disk]
auth_url = "{base}/authorize"
token_url = "{base}/token"
revoke_url = "{base}/revoke_token"
api_url = "{base}/v1/disk"
code_url = "{base}/verification_code"
download_hosts = []
"""

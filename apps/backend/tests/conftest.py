from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from plummy.api.dependencies import get_readiness
from plummy.application.health import CheckReadiness
from plummy.core.config import Settings, get_settings, load_settings

CONFIG_ENV_VARS = (
    "APP_ENV",
    "APP_DEBUG",
    "LOG_LEVEL",
    "SECRET_KEY",
    "SECRET_KEY_FILE",
    "DATABASE_URL",
    "DATABASE_URL_FILE",
    "REDIS_URL",
    "REDIS_URL_FILE",
    "CORS_ORIGINS",
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "API_DOCS_ENABLED",
    "PUBLIC_URL",
    "SETUP_MODE",
    "BOOTSTRAP_DIR",
    "BOOTSTRAP_TOKEN_TTL",
    "SESSION_IDLE_TTL",
    "SESSION_ABSOLUTE_TTL",
    "SESSION_COOKIE_SECURE",
    "SECRETS_KEYRING_FILE",
    "CONFIG_FILE",
    "STORAGE_BACKEND",
    "STORAGE_PATH",
    "QUARANTINE_TTL",
    "UPLOAD_MAX_BYTES",
    "CHAT_GENERATION_TIMEOUT_SECONDS",
    "CHAT_MAX_CONCURRENT_GENERATIONS",
    "DATABASE_INGESTION_ROLE",
)

# compose.yaml gives the backend container the address of the local model's service (ADR-043). A test that
# needs one names it; none may depend on the stack's.
for _name in ("EMBEDDING_SERVICE_URL", "EMBEDDING_SERVICE_CIDR"):
    os.environ.pop(_name, None)

DB_PASSWORD = "db-password-should-never-leak"
VALID_DATABASE_URL = f"postgresql+asyncpg://plummy:{DB_PASSWORD}@db.internal:5432/plummy"
VALID_REDIS_URL = "redis://redis.internal:6379/0"
VALID_SECRET_KEY = "s" * 40
# PUBLIC_URL is required in production (ADR-013); the test client's origin.
TEST_PUBLIC_URL = "https://testserver"
# Required in production. Settings validate only its presence; the composition root reads the file.
TEST_KEYRING_PATH = "/run/secrets/plummy-keyring.json"
# One writable storage root per test process; integration harnesses use their own tmp_path.
TEST_STORAGE_ROOT = Path(tempfile.mkdtemp(prefix="plummy-storage-"))


@pytest.fixture(autouse=True)
def _keep_pytest_log_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    """create_app() reconfigures root logging (JSON to stdout), which would detach pytest's caplog handler."""
    monkeypatch.setattr("plummy.main.configure_logging", lambda level: None)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Unit tests must not depend on the developer's or container's environment."""
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "database_url": VALID_DATABASE_URL,
        "redis_url": VALID_REDIS_URL,
        "public_url": TEST_PUBLIC_URL,
        # Explicit, so the container's SECRETS_KEYRING_FILE does not leak into tests.
        "secrets_keyring_file": None,
        "config_file": None,
        "storage_path": TEST_STORAGE_ROOT,
    }
    if overrides.get("app_env") == "production":
        values["secrets_keyring_file"] = TEST_KEYRING_PATH
    values.update(overrides)
    return load_settings(**values)


class FakeCheck:
    def __init__(self, name: str, error: BaseException | None = None, delay: float = 0.0) -> None:
        self.name = name
        self._error = error
        self._delay = delay
        self.calls = 0

    async def check(self) -> None:
        import asyncio

        self.calls += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error


def build_test_app(
    checks: list[FakeCheck] | None = None, **settings_overrides: Any
) -> tuple[FastAPI, CheckReadiness]:
    """App without lifespan resources: readiness is replaced with fake dependency checks."""
    from plummy.main import create_app

    app = create_app(make_settings(**settings_overrides))
    readiness = CheckReadiness(checks if checks is not None else [FakeCheck("database"), FakeCheck("redis")])
    app.dependency_overrides[get_readiness] = lambda: readiness
    return app, readiness


@pytest.fixture
async def client(clean_env: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    app, _ = build_test_app()
    async with make_client(app) as http_client:
        yield http_client


def make_client(app: FastAPI) -> httpx.AsyncClient:
    # raise_app_exceptions=False: the server-error handler response is returned like in production.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


# --- shards (CI) -------------------------------------------------------------------------------------------

# Integration tests run against PostgreSQL and the app; they take several times longer than a unit test.
_SHARD_WEIGHTS = {"integration": 5, "api": 2}


def shard_files(weights: dict[str, int], total: int) -> dict[str, int]:
    """Assign test files to ``total`` shards (0-based), heaviest first onto the lightest shard.

    Deterministic, so every CI job computes the same split; a file never spans shards (module fixtures).
    """
    loads = [0] * total
    assignment: dict[str, int] = {}
    for name, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0])):
        shard = loads.index(min(loads))
        assignment[name] = shard
        loads[shard] += weight
    return assignment


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """``PYTEST_SHARD=i/n`` keeps the tests of shard ``i`` (1-based) of ``n``; CI runs shards in parallel."""
    value = os.environ.get("PYTEST_SHARD")
    if not value:
        return
    try:
        index, total = (int(part) for part in value.split("/"))
    except ValueError:
        raise pytest.UsageError(f"PYTEST_SHARD must look like 1/3, not {value!r}") from None
    if not 1 <= index <= total:
        raise pytest.UsageError(f"PYTEST_SHARD {value!r}: the shard must be between 1 and {total}")
    weights: dict[str, int] = {}
    for item in items:
        name = item.nodeid.split("::", 1)[0]
        kind = name.split("/")[1] if name.count("/") >= 2 else ""
        weights[name] = weights.get(name, 0) + _SHARD_WEIGHTS.get(kind, 1)
    assignment = shard_files(weights, total)
    selected = [item for item in items if assignment[item.nodeid.split("::", 1)[0]] == index - 1]
    deselected = [item for item in items if assignment[item.nodeid.split("::", 1)[0]] != index - 1]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected

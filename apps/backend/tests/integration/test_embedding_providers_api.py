"""``/api/v1/settings/embedding-providers`` (ADR-043) on real PostgreSQL and Redis: the state of the local
model, its activation and what it means for knowledge bases. The inference service is a stand-in; the
installation in the worker has its own tests (``test_local_model_operation.py``)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from plummy.application.ingestion.pipeline import RunOutcome
from plummy.application.knowledge.embedding_migrations import AdvanceEmbeddingMigration
from plummy.application.local_models.ports import LocalRuntimeError
from plummy.domain.embedding_migrations import EmbeddingMigrationStatus
from plummy.domain.identity import SystemRole
from plummy.domain.local_models import BGE_M3
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.engine import create_engine, create_session_factory
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.integrations.ai.factory import HttpProviderGateway
from plummy.workers.app import MODEL_OPERATION_TASK, MODELS_QUEUE
from tests.fake_local_model import FakeLocalRuntime, use_local_runtime
from tests.integration.harness import running_auth_app
from tests.integration.rbac import active_user, audit_actions, login
from tests.integration.test_document_upload import Env, make_env, problem
from tests.integration.test_embedding_migrations import KBS, PROFILES
from tests.integration.test_embedding_migrations import URL as MIGRATIONS
from tests.integration.test_indexing import FakeEmbedder, extracted, index, state

pytestmark = pytest.mark.integration

URL = "/api/v1/settings/embedding-providers"
MODEL = f"{URL}/bge-m3"


@dataclass
class ModelEnv:
    env: Env
    runtime: FakeLocalRuntime
    gateway: HttpProviderGateway

    @property
    def admin(self) -> httpx.AsyncClient:
        return self.env.admin

    async def status(self) -> dict[str, Any]:
        response = await self.admin.get(f"{MODEL}/status")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def install(self) -> None:
        """What a finished operation of the worker leaves in the database."""
        await self.env.harness.sql(
            "UPDATE local_models SET status = 'installed', stage = NULL, operation_id = NULL, "
            "revision = :revision, downloaded_bytes = :size, installed_at = now()",
            revision=BGE_M3.revision,
            size=BGE_M3.size,
        )
        self.runtime.installed = True

    async def activate(self) -> dict[str, Any]:
        response = await self.admin.put(f"{URL}/active", json={"provider": "bge-m3"})
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def messages(self) -> list[Any]:
        return self.env.harness.queued_messages(MODELS_QUEUE)


@pytest.fixture
async def local(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[ModelEnv]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        runtime = FakeLocalRuntime(installed=False)
        gateway = use_local_runtime(harness, runtime)
        yield ModelEnv(await make_env(harness), runtime, gateway)


# --- state ----------------------------------------------------------------------------------------------


async def test_a_new_installation_has_no_model(local: ModelEnv) -> None:
    body = await local.status()
    assert body["installation_status"] == "not_downloaded"
    assert body["runtime_status"] == "unloaded"
    assert (body["is_active"], body["is_default"], body["is_loaded"]) == (False, False, False)
    assert (body["downloaded_bytes"], body["progress_percent"], body["download_size"]) == (0, 0, BGE_M3.size)
    assert (body["dimensions"], body["license"], body["name"]) == (1024, "MIT", "BGE-M3 (Local)")
    assert (body["memory_usage"], body["last_used_at"], body["error"]) == (None, None, None)
    assert (body["batch_size"], body["max_tokens"], body["auto_unload_timeout"]) == (8, 1024, 600)

    listed = (await local.admin.get(URL)).json()
    assert listed["default_embedding_profile_id"] is None
    assert [(item["name"], item["provider_type"], item["is_default"]) for item in listed["items"]] == [
        ("E", "openai", False)
    ]
    assert listed["items"][0]["knowledge_bases"] == 1
    assert listed["bge_m3"] == body
    assert (local.runtime.calls, local.messages()) == ([], [])  # looking starts nothing


async def test_no_service(local: ModelEnv) -> None:
    local.runtime.down = True
    body = await local.status()
    assert (body["service_available"], body["runtime_status"], body["disk_usage"]) == (False, None, None)
    problem(await local.admin.post(f"{MODEL}/download"), 503, "embedding_service_unavailable")
    assert local.messages() == []
    await local.install()
    problem(await local.admin.post(f"{MODEL}/load"), 503, "embedding_service_unavailable")
    problem(await local.admin.post(f"{MODEL}/unload"), 503, "embedding_service_unavailable")
    tested = (await local.admin.post(f"{MODEL}/test")).json()
    assert (tested["status"], tested["error"]) == ("failed", "runtime_unavailable")


async def test_a_removed_volume_shows(local: ModelEnv) -> None:
    await local.install()
    assert (await local.status())["installation_status"] == "installed"
    local.runtime.installed = False
    body = await local.status()
    assert (body["installation_status"], body["progress_percent"]) == ("not_downloaded", 0)
    problem(
        await local.admin.put(f"{URL}/active", json={"provider": "bge-m3"}), 409, "local_model_not_installed"
    )
    assert (await local.admin.post(f"{MODEL}/download")).status_code == 202
    assert (await local.status())["installation_status"] == "downloading"


# --- download and deletion ------------------------------------------------------------------------------


async def test_one_download_however_often_it_is_requested(local: ModelEnv) -> None:
    answers = await asyncio.gather(*(local.admin.post(f"{MODEL}/download") for _ in range(4)))
    assert [answer.status_code for answer in answers] == [202] * 4
    assert {answer.json()["installation_status"] for answer in answers} == {"downloading"}
    [message] = local.messages()
    assert message["headers"]["task"] == MODEL_OPERATION_TASK
    actions = await audit_actions(local.env.harness)
    assert actions.count("local_model.download_requested") == 1

    await local.env.harness.sql("UPDATE local_models SET downloaded_bytes = :half", half=BGE_M3.size // 2)
    body = await local.status()
    assert (body["progress_percent"], body["stage"]) == (49, "download")
    problem(await local.admin.delete(MODEL), 409, "local_model_operation_running")

    cancelled = await local.admin.post(f"{MODEL}/download/cancel")
    assert (cancelled.status_code, cancelled.json()["installation_status"]) == (202, "deleting")
    assert len(local.messages()) == 2
    problem(await local.admin.post(f"{MODEL}/download"), 409, "local_model_operation_running")
    assert (await local.admin.post(f"{MODEL}/download/cancel")).status_code == 202  # nothing left to cancel
    assert len(local.messages()) == 2


async def test_a_failed_installation_shows_a_code(local: ModelEnv) -> None:
    await local.env.harness.sql(
        "UPDATE local_models SET status = 'error', error_code = 'insufficient_disk_space'"
    )
    body = await local.status()
    assert (body["installation_status"], body["error"]) == ("error", "insufficient_disk_space")
    problem(await local.admin.post(f"{MODEL}/test"), 409, "local_model_not_installed")
    again = await local.admin.post(f"{MODEL}/download")
    assert (again.json()["installation_status"], again.json()["error"]) == ("downloading", None)


async def test_an_installed_model_is_not_downloaded_again(local: ModelEnv) -> None:
    await local.install()
    answer = await local.admin.post(f"{MODEL}/download")
    assert (answer.status_code, answer.json()["installation_status"]) == (202, "installed")
    assert local.messages() == []


async def test_delete(local: ModelEnv) -> None:
    await local.install()
    local.runtime.active = 1
    problem(await local.admin.delete(MODEL), 409, "local_model_busy")
    local.runtime.active = 0
    deleted = await local.admin.delete(MODEL)
    assert (deleted.status_code, deleted.json()["installation_status"]) == (202, "deleting")
    assert len(local.messages()) == 1
    assert "local_model.deleted" in await audit_actions(local.env.harness)


# --- memory and settings --------------------------------------------------------------------------------


async def test_load_and_unload(local: ModelEnv) -> None:
    problem(await local.admin.post(f"{MODEL}/load"), 409, "local_model_not_installed")
    await local.install()
    loaded = await local.admin.post(f"{MODEL}/load")
    assert loaded.status_code == 202
    body = loaded.json()
    assert (body["runtime_status"], body["is_loaded"], body["is_active"]) == ("ready", True, False)
    assert body["memory_usage"] == 1_600_000_000
    unloaded = (await local.admin.post(f"{MODEL}/unload")).json()
    assert (unloaded["runtime_status"], unloaded["installation_status"]) == ("unloaded", "installed")
    actions = await audit_actions(local.env.harness)
    assert actions[-2:] == ["local_model.loaded", "local_model.unloaded"]

    local.runtime.error = LocalRuntimeError("model_busy")
    problem(await local.admin.post(f"{MODEL}/unload"), 409, "local_model_busy")
    local.runtime.error = LocalRuntimeError("out_of_memory")
    failed = problem(await local.admin.post(f"{MODEL}/load"), 503, "local_model_runtime_failed")
    assert failed["reason"] == "out_of_memory"


async def test_check(local: ModelEnv) -> None:
    await local.install()
    body = (await local.admin.post(f"{MODEL}/test")).json()
    assert (body["status"], body["dimensions"], body["error"]) == ("ok", 1024, None)
    local.runtime.dimensions = 8
    body = (await local.admin.post(f"{MODEL}/test")).json()
    assert (body["status"], body["error"]) == ("failed", "invalid_vectors")


async def test_settings(local: ModelEnv) -> None:
    changed = await local.admin.patch(
        f"{MODEL}/settings", json={"batch_size": 4, "max_tokens": 2048, "auto_unload_timeout": 0}
    )
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert (body["batch_size"], body["max_tokens"], body["auto_unload_timeout"]) == (4, 2048, 0)
    assert local.runtime.calls == [("set_auto_unload", 0)]
    for field, value in (
        ("batch_size", 0),
        ("batch_size", 65),
        ("max_tokens", 511),
        ("max_tokens", 8193),
        ("auto_unload_timeout", 29),
        ("auto_unload_timeout", -1),
    ):
        refused = problem(
            await local.admin.patch(f"{MODEL}/settings", json={field: value}), 422, "validation_error"
        )
        assert [(e["field"], e["code"]) for e in refused["errors"]] == [(f"body.{field}", "out_of_range")]
    local.runtime.managed, local.runtime.auto_unload = True, 45
    body = await local.status()
    assert (body["auto_unload_timeout"], body["auto_unload_managed"]) == (45, True)
    problem(
        await local.admin.patch(f"{MODEL}/settings", json={"auto_unload_timeout": 60}),
        409,
        "setting_managed_by_server",
    )
    assert (await local.admin.patch(f"{MODEL}/settings", json={"batch_size": 8})).status_code == 200


# --- the embedding model of new knowledge bases ---------------------------------------------------------


async def test_activation(local: ModelEnv) -> None:
    problem(
        await local.admin.put(f"{URL}/active", json={"provider": "bge-m3"}), 409, "local_model_not_installed"
    )
    problem(await local.admin.post(KBS, json={"name": "No default"}), 422, "validation_error")
    await local.install()
    answers = await asyncio.gather(*(local.activate() for _ in range(3)))
    profile_id = answers[0]["default_embedding_profile_id"]
    assert {answer["default_embedding_profile_id"] for answer in answers} == {profile_id}
    body = answers[-1]
    [option] = [item for item in body["items"] if item["is_default"]]
    assert (option["provider_type"], option["model_id"], option["dimensions"]) == (
        "local_bge_m3",
        BGE_M3.model_id,
        1024,
    )
    assert (body["bge_m3"]["is_active"], body["bge_m3"]["is_loaded"]) == (True, False)
    assert body["bge_m3"]["embedding_profile_id"] == profile_id
    assert not [name for name, _ in local.runtime.calls if name in ("load", "embed")]
    assert (await audit_actions(local.env.harness)).count("embedding_provider.activated") == 1

    created = await local.admin.post(KBS, json={"name": "Local"})
    assert created.json()["embedding_profile_id"] == profile_id
    old = (await local.admin.get(f"{KBS}/{local.env.kb_id}")).json()
    assert old["embedding_profile_id"] != profile_id  # existing knowledge bases do not move by themselves

    problem(await local.admin.delete(MODEL), 409, "local_model_in_use")
    cleared = await local.admin.put(f"{URL}/active", json={"embedding_profile_id": None})
    assert cleared.json()["default_embedding_profile_id"] is None
    assert cleared.json()["bge_m3"]["is_active"]  # still used by a knowledge base
    in_use = problem(await local.admin.delete(MODEL), 409, "local_model_in_use")
    assert in_use["knowledge_base_ids"] == [created.json()["id"]]

    await local.admin.put(f"{URL}/active", json={"embedding_profile_id": old["embedding_profile_id"]})
    assert (await local.admin.get(URL)).json()["default_embedding_profile_id"] == old["embedding_profile_id"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"provider": "bge-m3", "embedding_profile_id": None},
        {"provider": "https://example.com/model"},
        {"provider": "bge-m3", "url": "https://example.com"},
    ],
)
async def test_the_choice_is_unambiguous(local: ModelEnv, body: dict[str, Any]) -> None:
    problem(await local.admin.put(f"{URL}/active", json=body), 422, "validation_error")


async def test_names_given_by_an_administrator_are_kept(local: ModelEnv) -> None:
    await local.install()
    listed = (await local.admin.get(URL)).json()["items"][0]
    renamed = await local.admin.patch(
        f"{PROFILES}/{listed['embedding_profile_id']}", json={"name": "BGE-M3 (Local)"}
    )
    assert renamed.status_code == 200
    items = (await local.activate())["items"]
    assert {item["name"] for item in items} == {"BGE-M3 (Local)", "BGE-M3 (Local) 2"}
    [option] = [item for item in items if item["is_default"]]
    assert (option["name"], option["provider_name"]) == ("BGE-M3 (Local) 2", "BGE-M3 (Local)")


async def test_the_local_provider_is_managed_only_here(local: ModelEnv) -> None:
    created = await local.admin.post("/api/v1/providers", json={"name": "L", "provider_type": "local_bge_m3"})
    problem(created, 422, "validation_error")
    await local.install()
    [option] = [item for item in (await local.activate())["items"] if item["is_default"]]
    provider = f"/api/v1/providers/{option['provider_id']}"
    for body in ({"base_url": "https://example.com"}, {"api_key": "sk-something"}):
        problem(await local.admin.patch(provider, json=body), 422, "validation_error")
    problem(await local.admin.post(f"{provider}/models", json={"model_id": "chat"}), 422, "validation_error")
    another = {"name": "X", "provider_id": option["provider_id"], "model_id": "x", "dimensions": 1024}
    problem(await local.admin.post(PROFILES, json=another), 422, "validation_error")
    tested = (await local.admin.post(f"{provider}/test")).json()
    assert (tested["status"], tested["models"]) == ("ok", [BGE_M3.model_id])
    assert not local.runtime.loaded


async def test_a_deleted_model_cannot_be_chosen(local: ModelEnv) -> None:
    await local.install()
    profile_id = (await local.activate())["default_embedding_profile_id"]
    await local.admin.put(f"{URL}/active", json={"embedding_profile_id": None})
    assert (await local.admin.delete(MODEL)).status_code == 202
    refused = [
        await local.admin.post(KBS, json={"name": "Late", "embedding_profile_id": profile_id}),
        await local.admin.put(f"{URL}/active", json={"embedding_profile_id": profile_id}),
        await local.admin.post(
            MIGRATIONS, json={"target_profile_id": profile_id, "knowledge_base_ids": [local.env.kb_id]}
        ),
    ]
    for response in refused:
        [error] = problem(response, 422, "validation_error")["errors"]
        assert error["code"] == "local_model_not_installed"


# --- retrieval ------------------------------------------------------------------------------------------


async def spaces(local: ModelEnv) -> dict[str, int]:
    rows = await local.env.harness.sql(
        "SELECT p.model_id, count(*) FROM embeddings e "
        "JOIN embedding_provider_configs p ON p.id = e.embedding_config_id "
        "WHERE e.dimensions = p.dimensions GROUP BY p.model_id"
    )
    return {row[0]: int(row[1]) for row in rows}


async def test_documents_and_questions_use_the_local_model(local: ModelEnv) -> None:
    await local.install()
    await local.activate()
    kb = (await local.admin.post(KBS, json={"name": "Local"})).json()
    local.env.kb_id = kb["id"]
    job_id, document_id = await extracted(local.env)
    assert await index(local.env, job_id, FakeEmbedder(), gateway=local.gateway) is RunOutcome.SUCCEEDED
    assert (await state(local.env, document_id))[0] == "indexed"
    assert local.runtime.loaded  # by the first request
    assert set(await spaces(local)) == {BGE_M3.model_id}

    found = await local.admin.post(f"{KBS}/{kb['id']}/search", json={"query": "Leave is 28 days."})
    assert found.status_code == 200, found.text
    assert found.json()["items"]
    assert local.runtime.calls[-1][1][-1] is True  # a question goes ahead of the indexing
    usage = await local.env.harness.sql(
        "SELECT DISTINCT provider_type, model_id FROM ai_usage_events WHERE operation <> 'chat'"
    )
    assert [tuple(row) for row in usage] == [("local_bge_m3", BGE_M3.model_id)]

    local.runtime.down = True
    failed = await local.admin.post(f"{KBS}/{kb['id']}/search", json={"query": "days"})
    assert failed.status_code == 502, failed.text
    assert "embedding-service" not in failed.text


async def test_moving_a_knowledge_base_to_the_local_model_and_back(local: ModelEnv) -> None:
    """The vectors of the previous model answer until the switch, and stay for the way back (ADR-042)."""
    job_id, document_id = await extracted(local.env)
    assert await index(local.env, job_id, FakeEmbedder()) is RunOutcome.SUCCEEDED
    old = (await local.admin.get(f"{KBS}/{local.env.kb_id}")).json()["embedding_profile_id"]
    before = await spaces(local)
    await local.install()
    new = (await local.activate())["default_embedding_profile_id"]

    started = await local.admin.post(
        MIGRATIONS, json={"target_profile_id": new, "knowledge_base_ids": [local.env.kb_id]}
    )
    assert started.status_code == 202, started.text
    assert (await local.status())["migrating"]
    await local.admin.put(f"{URL}/active", json={"embedding_profile_id": None})
    problem(await local.admin.delete(MODEL), 409, "local_model_in_use")
    engine = create_engine(local.env.harness.settings, application_name="plummy-test-worker")
    try:
        advance = AdvanceEmbeddingMigration(
            SqlAlchemyUnitOfWorkFactory(create_session_factory(engine)),
            local.env.harness.resources.jobs,
            SystemClock(),
        )
        await advance.execute(started.json()["id"])
        assert (await local.admin.get(f"{KBS}/{local.env.kb_id}")).json()["embedding_profile_id"] == old
        [(embed_job,)] = await local.env.harness.sql("SELECT id FROM ingestion_jobs WHERE kind = 'embed'")
        assert await index(local.env, str(embed_job), FakeEmbedder(), gateway=local.gateway) is (
            RunOutcome.SUCCEEDED
        )
        assert await advance.execute(started.json()["id"]) is EmbeddingMigrationStatus.COMPLETED
    finally:
        await engine.dispose()
    assert (await local.admin.get(f"{KBS}/{local.env.kb_id}")).json()["embedding_profile_id"] == new
    after = await spaces(local)
    assert after["m"] == before["m"] == after[BGE_M3.model_id]
    assert (await state(local.env, document_id))[0] == "indexed"


# --- permissions ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", [SystemRole.MEMBER, SystemRole.KNOWLEDGE_MANAGER, SystemRole.AUDITOR])
async def test_only_administrators_manage_the_model(local: ModelEnv, role: SystemRole) -> None:
    await active_user(local.env.harness, local.admin, "someone@example.com", [role.value])
    async with local.env.harness.new_client() as client:
        assert (await login(client, "someone@example.com")).status_code == 200
        for method, path, body in (
            ("POST", f"{MODEL}/download", None),
            ("POST", f"{MODEL}/download/cancel", None),
            ("PATCH", f"{MODEL}/settings", {"batch_size": 1}),
            ("POST", f"{MODEL}/load", None),
            ("POST", f"{MODEL}/unload", None),
            ("POST", f"{MODEL}/test", None),
            ("DELETE", MODEL, None),
            ("PUT", f"{URL}/active", {"provider": "bge-m3"}),
        ):
            assert (await client.request(method, path, json=body)).status_code == 403, path
    assert (local.runtime.calls, local.messages()) == ([], [])


async def test_errors_show_no_paths_or_addresses(local: ModelEnv) -> None:
    await local.install()
    local.runtime.error = LocalRuntimeError("model_load_failed")
    text = (await local.admin.post(f"{MODEL}/load")).text + (await local.admin.post(f"{MODEL}/test")).text
    for secret in (str(local.env.harness.settings.embedding_models_path), "http://", "embedding-service:"):
        assert secret not in text

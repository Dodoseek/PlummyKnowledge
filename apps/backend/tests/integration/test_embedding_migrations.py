"""Moving knowledge bases to another embedding profile (ADR-042) on real PostgreSQL, Redis and storage.

Search must never compare vectors of different profiles: every test that changes something checks which
profile the knowledge bases use and that all searchable chunks have its vectors.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from plummy.application.ai.ports import (
    CancellationToken,
    EmbeddingResult,
    ProviderAuthError,
    ProviderTimeoutError,
    UsageMeter,
)
from plummy.application.ingestion import indexing
from plummy.application.ingestion.pipeline import RunOutcome
from plummy.application.knowledge.embedding_migrations import AdvanceEmbeddingMigration
from plummy.application.knowledge.profiles import DeleteProfileVectors
from plummy.application.sources.sync import SUPERSEDED
from plummy.composition import maintenance_runner
from plummy.domain.embedding_migrations import EmbeddingMigrationStatus
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.engine import create_engine, create_session_factory
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.db.vector_index import PgVectorIndexManager
from plummy.workers.app import (
    DELETE_VECTORS_TASK,
    EMBEDDING_MIGRATION_TASK,
    EMBEDDINGS_QUEUE,
    MAINTENANCE_QUEUE,
    VECTOR_INDEX_TASK,
)
from tests.integration.harness import running_auth_app
from tests.integration.rbac import audit_actions
from tests.integration.test_document_upload import Env, job_row, make_env, problem, run, uploaded
from tests.integration.test_indexing import MARKDOWN, FakeEmbedder, extracted, index, state

pytestmark = pytest.mark.integration

URL = "/api/v1/embedding-migrations"
PROFILES = "/api/v1/embedding-profiles"
KBS = "/api/v1/knowledge-bases"
MISSING = "00000000-0000-7000-8000-000000000000"


@dataclass
class ModelEmbedder(FakeEmbedder):
    """Fails for the models in ``broken``; ``before`` runs once, ahead of the first call for its model."""

    broken: dict[str, Exception] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    before: dict[str, Any] = field(default_factory=dict)

    async def embed(
        self,
        texts: Sequence[str],
        *,
        model_id: str,
        cancel: CancellationToken,
        usage: UsageMeter | None = None,
    ) -> EmbeddingResult:
        self.models.append(model_id)
        if (action := self.before.pop(model_id, None)) is not None:
            await action()
        if model_id in self.broken:
            raise self.broken[model_id]
        return await super().embed(texts, model_id=model_id, cancel=cancel, usage=usage)


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        yield await make_env(harness)


async def current_profile(env: Env, kb_id: str | None = None) -> str:
    kb = (await env.admin.get(f"{KBS}/{kb_id or env.kb_id}")).json()
    profile_id: str = kb["embedding_profile_id"]
    return profile_id


async def new_profile(env: Env, model: str = "new", **extra: Any) -> str:
    source = (await env.admin.get(f"{PROFILES}/{await current_profile(env)}")).json()
    created = await env.admin.post(
        PROFILES,
        json={
            "name": f"Profile {model}",
            "provider_id": source["provider_id"],
            "model_id": model,
            "dimensions": 8,
            **extra,
        },
    )
    assert created.status_code == 201, created.text
    profile_id: str = created.json()["id"]
    return profile_id


async def new_kb(env: Env, name: str, profile_id: str | None = None) -> str:
    created = await env.admin.post(
        KBS, json={"name": name, "embedding_profile_id": profile_id or await current_profile(env)}
    )
    assert created.status_code == 201, created.text
    kb_id: str = created.json()["id"]
    return kb_id


async def start(env: Env, target: str, *kb_ids: str) -> httpx.Response:
    return await env.admin.post(
        URL, json={"target_profile_id": target, "knowledge_base_ids": list(kb_ids or (env.kb_id,))}
    )


async def started(env: Env, target: str, *kb_ids: str) -> dict[str, Any]:
    response = await start(env, target, *kb_ids)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


async def advance(env: Env, migration_id: str) -> EmbeddingMigrationStatus | None:
    """What the ``advance_embedding_migration`` task does."""
    engine = create_engine(env.harness.settings, application_name="plummy-test-worker")
    try:
        uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
        runner = AdvanceEmbeddingMigration(uow, env.harness.resources.jobs, SystemClock())
        return await runner.execute(UUID(migration_id))
    finally:
        await engine.dispose()


async def embed_jobs(env: Env, status: str = "queued") -> list[str]:
    rows = await env.harness.sql(
        "SELECT id FROM ingestion_jobs WHERE kind = 'embed' AND status = :status ORDER BY queued_at, id",
        status=status,
    )
    return [str(row[0]) for row in rows]


async def indexed(env: Env, filename: str = "policy.md", data: bytes = MARKDOWN) -> str:
    job_id, document_id = await extracted(env, filename, data)
    assert await index(env, job_id, FakeEmbedder()) is RunOutcome.SUCCEEDED
    return document_id


async def lacking(env: Env, profile_id: str) -> int:
    """Searchable chunks without a vector of the profile."""
    [(count,)] = await env.harness.sql(
        "SELECT count(*) FROM documents d JOIN document_versions v ON v.id = d.current_version_id "
        "JOIN document_chunks c ON c.document_version_id = v.id AND c.chunk_set = v.active_chunk_set "
        "WHERE d.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM embeddings e "
        "WHERE e.chunk_id = c.id AND e.embedding_config_id = :profile)",
        profile=UUID(profile_id),
    )
    return int(count)


async def vectors(env: Env, profile_id: str) -> int:
    body = (await env.admin.get(f"{PROFILES}/{profile_id}/vectors")).json()
    count: int = body["vectors"]
    return count


async def migrate(env: Env, target: str, *kb_ids: str) -> str:
    """A whole migration without errors."""
    migration_id: str = (await started(env, target, *kb_ids))["id"]
    await advance(env, migration_id)
    for job_id in await embed_jobs(env):
        assert await index(env, job_id, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, migration_id) is EmbeddingMigrationStatus.COMPLETED
    return migration_id


async def assistant(env: Env, name: str, *kb_ids: str) -> str:
    provider_id = (await env.admin.get("/api/v1/providers")).json()["items"][0]["id"]
    model = await env.admin.post(f"/api/v1/providers/{provider_id}/models", json={"model_id": f"gpt-{name}"})
    assert model.status_code == 201, model.text
    created = await env.admin.post(
        "/api/v1/assistants",
        json={
            "name": name,
            "model_config_id": model.json()["id"],
            "embedding_profile_id": await current_profile(env, kb_ids[0]),
            "knowledge_base_ids": list(kb_ids),
        },
    )
    assert created.status_code == 201, created.text
    assistant_id: str = created.json()["id"]
    return assistant_id


# --- the normal course --------------------------------------------------------------------------------------


async def test_the_switch_waits_for_every_document_and_keeps_the_old_vectors(env: Env) -> None:
    old = await current_profile(env)
    first, second = await indexed(env), await indexed(env, "other.md", b"# Other\n\nMore text.")
    target = await new_profile(env)
    body = await started(env, target)
    assert body["status"] == "running"
    assert body["target_profile_id"] == target
    assert body["knowledge_bases"] == [{"id": env.kb_id, "name": "KB", "previous_profile_id": old}]
    assert body["progress"] == {
        "documents_total": 2, "documents_ready": 0, "documents_failed": 0, "failed_documents": []
    }  # fmt: skip
    # nothing but identifiers in the messages: the index of the target profile, then the first step
    tasks = [m["headers"]["task"] for m in env.harness.queued_messages(MAINTENANCE_QUEUE)]
    assert tasks.count(EMBEDDING_MIGRATION_TASK) == 1
    assert VECTOR_INDEX_TASK in tasks

    before = await state(env, first)
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    jobs = await embed_jobs(env)
    assert len(jobs) == 2
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    assert await embed_jobs(env) == jobs  # repeating the step adds nothing
    published = [m["headers"]["argsrepr"] for m in env.harness.queued_messages(EMBEDDINGS_QUEUE)]
    assert all(repr([job]) in published for job in jobs)

    assert await index(env, jobs[0], FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await job_row(env, jobs[0]) == ("succeeded", "persist", "processed", 1, None)
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    assert await current_profile(env) == old  # search still uses the complete set
    progress = (await env.admin.get(f"{URL}/{body['id']}")).json()["progress"]
    assert (progress["documents_total"], progress["documents_ready"]) == (2, 1)

    assert await index(env, jobs[1], FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert await current_profile(env) == target
    assert await lacking(env, target) == 0
    assert await lacking(env, old) == 0  # kept for the way back
    assert await state(env, first) == before  # the documents themselves did not change
    assert (await state(env, second))[0] == "indexed"
    done = (await env.admin.get(f"{URL}/{body['id']}")).json()
    assert (done["status"], done["progress"], done["error_code"]) == ("completed", None, None)
    assert done["finished_at"] is not None
    actions = await audit_actions(env.harness)
    assert actions[-1] == "kb.embedding_migration.completed"
    assert "kb.embedding_migration.started" in actions
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED  # a late message


async def test_going_back_needs_no_provider_call(env: Env) -> None:
    old = await current_profile(env)
    await indexed(env)
    target = await new_profile(env)
    await migrate(env, target)
    back = await started(env, old)
    assert back["progress"]["documents_ready"] == 1
    assert await advance(env, back["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert await current_profile(env) == old
    assert await embed_jobs(env) == []


async def test_an_empty_knowledge_base_switches_at_once(env: Env) -> None:
    target = await new_profile(env)
    body = await started(env, target)
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert await current_profile(env) == target


async def test_the_last_job_asks_for_the_switch(env: Env) -> None:
    await indexed(env)
    body = await started(env, await new_profile(env))
    await advance(env, body["id"])

    def steps() -> int:
        messages = env.harness.queued_messages(MAINTENANCE_QUEUE)
        return sum(m["headers"]["task"] == EMBEDDING_MIGRATION_TASK for m in messages)

    before = steps()
    [job] = await embed_jobs(env)
    assert await index(env, job, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert steps() == before + 1


async def test_the_periodic_task_moves_every_running_migration(env: Env) -> None:
    body = await started(env, await new_profile(env))
    async with maintenance_runner(env.harness.settings) as services:
        assert await services.embedding_migrations.execute_all() == 1
        assert await services.embedding_migrations.execute_all() == 0
    assert (await env.admin.get(f"{URL}/{body['id']}")).json()["status"] == "completed"


# --- documents that change meanwhile ------------------------------------------------------------------------


async def test_a_document_indexed_meanwhile_gets_both_sets(env: Env) -> None:
    old = await current_profile(env)
    target = await new_profile(env)
    body = await started(env, target)
    job_id, _ = await extracted(env)
    embedder = ModelEmbedder()
    assert await index(env, job_id, embedder) is RunOutcome.SUCCEEDED
    assert embedder.models == ["m", "new"]
    assert (await lacking(env, old), await lacking(env, target)) == (0, 0)
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert await embed_jobs(env) == []


@pytest.mark.parametrize("error", [ProviderAuthError(), ProviderTimeoutError()])
async def test_the_new_provider_does_not_hold_up_uploads(env: Env, error: Exception) -> None:
    target = await new_profile(env)
    body = await started(env, target)
    job_id, document_id = await extracted(env)
    assert await index(env, job_id, ModelEmbedder(broken={"new": error})) is RunOutcome.SUCCEEDED
    assert await state(env, document_id) == ("indexed", "ready", 1, True, None)
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING  # not before its vectors exist
    [job] = await embed_jobs(env)
    assert await index(env, job, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


async def test_a_slow_new_model_does_not_hold_up_uploads(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    body = await started(env, await new_profile(env))
    job_id, document_id = await extracted(env)

    async def hang() -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(indexing, "AHEAD_BUDGET_SECONDS", 0.2)
    async with asyncio.timeout(30):
        assert await index(env, job_id, ModelEmbedder(before={"new": hang})) is RunOutcome.SUCCEEDED
    assert await state(env, document_id) == ("indexed", "ready", 1, True, None)
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    assert await index(env, job, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


@pytest.mark.parametrize("whole_base", [False, True])
async def test_reindex_does_not_mistake_an_embed_job_for_itself(env: Env, whole_base: bool) -> None:
    document_id = await indexed(env)
    target = await new_profile(env)
    body = await started(env, target)
    await advance(env, body["id"])
    [embed] = await embed_jobs(env)
    url = f"{KBS}/{env.kb_id}/reindex" if whole_base else f"/api/v1/documents/{document_id}/reindex"
    response = await env.admin.post(url)
    assert response.status_code == 202, response.text
    [(reindex,)] = await env.harness.sql(
        "SELECT id FROM ingestion_jobs WHERE kind = 'reindex' AND status = 'queued'"
    )
    assert await index(env, str(reindex), FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await index(env, embed, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert (await current_profile(env), await lacking(env, target)) == (target, 0)


async def test_a_job_replaced_by_a_sync_is_not_a_failed_document(env: Env) -> None:
    """The newer version may fail: the present one then still needs its vectors."""
    await indexed(env)
    body = await started(env, await new_profile(env))
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    await env.harness.sql(
        "UPDATE ingestion_jobs SET status = 'cancelled', error_code = :code, finished_at = now() "
        "WHERE id = :id",
        id=UUID(job),
        code=SUPERSEDED,
    )
    progress = (await env.admin.get(f"{URL}/{body['id']}")).json()["progress"]
    assert (progress["documents_failed"], progress["failed_documents"]) == (0, [])
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    [again] = await embed_jobs(env)
    assert again != job
    assert await index(env, again, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


async def test_a_switch_while_a_document_is_embedded_does_not_lose_it(env: Env) -> None:
    """The document was read before the switch and activated after it: it must get the new vectors first."""
    target = await new_profile(env)
    job_id, _ = await extracted(env)

    async def switch() -> None:
        body = await started(env, target)
        assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED  # no indexed document yet

    embedder = ModelEmbedder(before={"m": switch})
    assert await index(env, job_id, embedder) is RunOutcome.SUCCEEDED
    assert embedder.models == ["m", "new"]
    assert await current_profile(env) == target
    assert await lacking(env, target) == 0


async def test_concurrent_steps_and_jobs_end_in_one_complete_switch(env: Env) -> None:
    for number in range(4):
        await indexed(env, f"{number}.md", f"# Doc {number}\n\nText {number}.".encode())
    target = await new_profile(env)
    body = await started(env, target)
    await asyncio.gather(*(advance(env, body["id"]) for _ in range(3)))
    jobs = await embed_jobs(env)
    assert len(jobs) == 4
    await asyncio.gather(
        *(index(env, job, FakeEmbedder()) for job in jobs), *(advance(env, body["id"]) for _ in range(3))
    )
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    assert (await current_profile(env), await lacking(env, target)) == (target, 0)


async def test_a_deleted_document_does_not_hold_the_switch(env: Env) -> None:
    document_id = await indexed(env)
    body = await started(env, await new_profile(env))
    await advance(env, body["id"])
    assert (await env.admin.delete(f"/api/v1/documents/{document_id}")).status_code == 204
    assert await embed_jobs(env) == []  # cancelled with the document
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


# --- failures -----------------------------------------------------------------------------------------------


async def test_a_failed_document_blocks_the_switch_until_it_is_retried(env: Env) -> None:
    old = await current_profile(env)
    document_id = await indexed(env)
    target = await new_profile(env)
    body = await started(env, target)
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    before = await state(env, document_id)
    assert await index(env, job, ModelEmbedder(broken={"new": ProviderAuthError()})) is RunOutcome.FAILED
    assert await job_row(env, job) == ("failed", "embed", None, 1, "provider_auth_failed")
    assert await state(env, document_id) == before  # still found by the current profile

    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    assert await embed_jobs(env) == []  # not repeated on its own
    progress = (await env.admin.get(f"{URL}/{body['id']}")).json()["progress"]
    assert progress["documents_failed"] == 1
    assert progress["failed_documents"] == [
        {
            "document_id": document_id,
            "filename": "policy.md",
            "job_id": job,
            "error_code": "provider_auth_failed",
        }
    ]
    assert await current_profile(env) == old

    retried = await env.admin.post(f"{URL}/{body['id']}/retry")
    assert retried.status_code == 202, retried.text
    assert retried.json()["progress"]["documents_failed"] == 0
    await advance(env, body["id"])
    [again] = await embed_jobs(env)
    assert await index(env, again, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


async def test_the_jobs_api_retries_and_cancels_embed_jobs_without_touching_the_document(env: Env) -> None:
    document_id = await indexed(env)
    body = await started(env, await new_profile(env))
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    before = await state(env, document_id)
    assert (await env.admin.post(f"/api/v1/jobs/ingestion/{job}/cancel")).status_code == 200
    assert await state(env, document_id) == before
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.RUNNING
    assert (await env.admin.post(f"/api/v1/jobs/ingestion/{job}/retry")).status_code == 202
    assert await state(env, document_id) == before
    assert (await job_row(env, job))[:2] == ("queued", "embed")
    assert await index(env, job, FakeEmbedder()) is RunOutcome.SUCCEEDED
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED


async def test_the_extract_worker_leaves_embed_jobs_alone(env: Env) -> None:
    await indexed(env)
    body = await started(env, await new_profile(env))
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    assert await run(env, job) is RunOutcome.SKIPPED
    assert (await job_row(env, job))[0] == "queued"


async def test_a_retired_target_fails_the_migration(env: Env) -> None:
    old = await current_profile(env)
    await indexed(env)
    target = await new_profile(env)
    body = await started(env, target)
    await advance(env, body["id"])
    assert (await env.admin.patch(f"{PROFILES}/{target}", json={"status": "retired"})).status_code == 200
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.FAILED
    failed = (await env.admin.get(f"{URL}/{body['id']}")).json()
    assert failed["error_code"] == "embedding_profile_unavailable"
    assert await current_profile(env) == old
    assert await embed_jobs(env) == []
    assert (await audit_actions(env.harness))[-1] == "kb.embedding_migration.failed"


async def test_a_deleted_knowledge_base_ends_the_migration(env: Env) -> None:
    body = await started(env, await new_profile(env))
    deleted = await env.admin.delete(f"{KBS}/{env.kb_id}")
    assert deleted.status_code in (202, 204), deleted.text
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.CANCELLED
    row = (await env.admin.get(f"{URL}/{body['id']}")).json()
    assert row["error_code"] == "knowledge_bases_deleted"


async def test_cancel_keeps_the_profile_and_allows_a_new_start(env: Env) -> None:
    old = await current_profile(env)
    await indexed(env)
    target = await new_profile(env)
    body = await started(env, target)
    await advance(env, body["id"])
    [job] = await embed_jobs(env)
    cancelled = await env.admin.post(f"{URL}/{body['id']}/cancel")
    assert (cancelled.status_code, cancelled.json()["status"]) == (200, "cancelled")
    assert (await job_row(env, job))[4] == "embedding_migration_cancelled"
    assert await index(env, job, FakeEmbedder()) is RunOutcome.SKIPPED  # its message arrives anyway
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.CANCELLED
    assert await current_profile(env) == old
    for action in ("cancel", "retry"):
        problem(await env.admin.post(f"{URL}/{body['id']}/{action}"), 409, "invalid_state")
    await migrate(env, target)
    listed = (await env.admin.get(URL)).json()["items"]
    assert [item["status"] for item in listed] == ["completed", "cancelled"]
    assert [i["status"] for i in (await env.admin.get(f"{URL}?status=cancelled")).json()["items"]] == [
        "cancelled"
    ]


# --- what may start ----------------------------------------------------------------------------------------


async def test_knowledge_bases_of_one_assistant_move_together(env: Env) -> None:
    old = await current_profile(env)
    second, third = await new_kb(env, "Second"), await new_kb(env, "Third")
    await new_kb(env, "Alone")
    one, two = await assistant(env, "one", env.kb_id, second), await assistant(env, "two", second, third)
    target = await new_profile(env)
    refused = problem(await start(env, target), 409, "embedding_migration_incomplete_group")
    assert refused["missing_knowledge_base_ids"] == sorted([second, third])
    assert refused["assistant_ids"] == sorted([one, two])

    body = await started(env, target, env.kb_id, second, third)
    changed = {"knowledge_base_ids": [env.kb_id]}
    problem(
        await env.admin.patch(f"/api/v1/assistants/{one}", json=changed), 409, "embedding_migration_running"
    )
    assert (await env.admin.patch(f"/api/v1/assistants/{one}", json={"name": "Renamed"})).status_code == 200
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED
    for kb_id in (env.kb_id, second, third):
        assert await current_profile(env, kb_id) == target
    for assistant_id in (one, two):
        found = (await env.admin.get(f"/api/v1/assistants/{assistant_id}")).json()
        assert found["embedding_profile_id"] == target
    assert (await env.admin.patch(f"/api/v1/assistants/{one}", json=changed)).status_code == 200
    assert old != target


async def test_only_one_migration_per_knowledge_base(env: Env) -> None:
    first, second = await new_profile(env), await new_profile(env, "third")
    responses = await asyncio.gather(start(env, first), start(env, second))
    assert sorted(r.status_code for r in responses) == [202, 409]
    problem(await start(env, second), 409, "embedding_migration_running")


async def test_requests_that_cannot_start(env: Env) -> None:
    async def refused(target: str, *kb_ids: str) -> tuple[str, str]:
        error = problem(await start(env, target, *kb_ids), 422, "validation_error")["errors"][0]
        return error["field"], error["code"]

    target = await new_profile(env)
    assert await refused(MISSING) == ("body.target_profile_id", "unknown_embedding_profile")
    assert await refused(target, MISSING) == ("body.knowledge_base_ids", "unknown_knowledge_base")
    assert await refused(await current_profile(env)) == ("body.knowledge_base_ids", "already_uses_profile")
    retired = await new_profile(env, "retired")
    await env.admin.patch(f"{PROFILES}/{retired}", json={"status": "retired"})
    assert await refused(retired) == ("body.target_profile_id", "embedding_profile_not_active")
    empty = await env.admin.post(URL, json={"target_profile_id": target, "knowledge_base_ids": []})
    assert empty.status_code == 422
    await indexed(env)
    short = await new_profile(env, "short", max_input_tokens=1)
    assert await refused(short) == ("body.target_profile_id", "chunks_exceed_model_input")
    await env.harness.sql("UPDATE ai_providers SET enabled = false")
    assert await refused(target) == ("body.target_profile_id", "provider_disabled")
    assert await env.harness.sql("SELECT count(*) FROM embedding_migrations") == [(0,)]
    problem(await env.admin.get(f"{URL}/{MISSING}"), 404, "not_found")


# --- vectors nobody uses -----------------------------------------------------------------------------------


async def test_old_vectors_are_deleted_only_on_request_and_only_when_unused(env: Env) -> None:
    old = await current_profile(env)
    document_id = await indexed(env)
    in_use = (await env.admin.get(f"{PROFILES}/{old}/vectors")).json()
    assert in_use == {"vectors": 3, "knowledge_bases": 1, "running_migrations": 0, "deletable": False}
    problem(await env.admin.delete(f"{PROFILES}/{old}/vectors"), 409, "embedding_profile_in_use")
    target = await new_profile(env)
    await migrate(env, target)

    accepted = await env.admin.delete(f"{PROFILES}/{old}/vectors")
    assert (accepted.status_code, accepted.json()["deletable"]) == (202, True)
    tasks = [m["headers"]["task"] for m in env.harness.queued_messages(MAINTENANCE_QUEUE)]
    assert DELETE_VECTORS_TASK in tasks
    assert await vectors(env, old) == 3  # in the background

    async def delete(profile_id: str) -> int:
        engine = create_engine(env.harness.settings, application_name="plummy-test-worker")
        try:
            uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
            deletion = DeleteProfileVectors(uow, PgVectorIndexManager(engine), env.harness.resources.jobs)
            return await deletion.execute(UUID(profile_id))
        finally:
            await engine.dispose()

    assert await delete(old) == 3
    assert (await vectors(env, old), await vectors(env, target)) == (0, 3)
    assert await delete(target) == 0  # in use: the background part checks again
    assert await vectors(env, target) == 3
    assert (await state(env, document_id))[0] == "indexed"
    assert "embedding_profile.vectors_deleted" in await audit_actions(env.harness)

    # The way back is still open: the vectors are built again.
    await migrate(env, old)
    assert (await current_profile(env), await lacking(env, old)) == (old, 0)
    problem(await env.admin.delete(f"{PROFILES}/{MISSING}/vectors"), 404, "not_found")


async def test_a_profile_taken_back_while_its_index_is_dropped_gets_a_new_one(env: Env) -> None:
    old = await current_profile(env)
    await indexed(env)
    await migrate(env, await new_profile(env))

    def index_requests() -> int:
        tasks = [m["headers"]["task"] for m in env.harness.queued_messages(MAINTENANCE_QUEUE)]
        return tasks.count(VECTOR_INDEX_TASK)

    class Dropping(PgVectorIndexManager):
        async def drop(self, profile_id: UUID) -> bool:
            await started(env, old)  # and its request for the index still finds the old one
            self.requests = index_requests()
            return await super().drop(profile_id)

    engine = create_engine(env.harness.settings, application_name="plummy-test-worker")
    try:
        indexes = Dropping(engine)
        uow = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
        deletion = DeleteProfileVectors(uow, indexes, env.harness.resources.jobs)
        assert await deletion.execute(UUID(old)) == 0
    finally:
        await engine.dispose()
    assert await vectors(env, old) == 3
    assert index_requests() == indexes.requests + 1


async def test_an_unfinished_upload_is_not_part_of_the_migration(env: Env) -> None:
    await uploaded(env, "later.md", MARKDOWN)
    body = await started(env, await new_profile(env))
    assert body["progress"]["documents_total"] == 0
    assert await advance(env, body["id"]) is EmbeddingMigrationStatus.COMPLETED

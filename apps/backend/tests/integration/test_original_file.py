"""``GET /api/v1/documents/{id}/versions/{vid}/file`` (ADR-032, API_CONTRACTS.md §2.11, SC-05).

The original PDF is served with the viewer's access rule (KB ``read`` on every request, ``404`` without it),
only for PDF versions whose original is kept, with headers that keep it out of the app's origin, and every
opening is audited without the file name.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from plummy.application.storage import StorageArea, StorageKey
from tests.integration.harness import running_auth_app
from tests.integration.test_document_upload import Env, make_env
from tests.integration.test_knowledge_bases_api import signed_in
from tests.integration.test_retrieval import TextEmbedder, create_kb, grant, indexed
from tests.integration.test_source_viewer import chunks_of, not_found
from tests.pdf_samples import pdf_bytes

pytestmark = pytest.mark.integration

PDF = pdf_bytes([["Vacation policy", "Employees get 28 days of paid leave."], ["Transfers"]])
FILENAME = "Политика отпусков 2026.pdf"


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        yield await make_env(harness)


def url(document_id: str, version_id: str) -> str:
    return f"/api/v1/documents/{document_id}/versions/{version_id}/file"


async def pdf_document(env: Env, kb_id: str | None = None, filename: str = FILENAME) -> tuple[str, str]:
    document_id = await indexed(env, kb_id or env.kb_id, filename, PDF, TextEmbedder())
    version_id, _ = await chunks_of(env, document_id)
    return document_id, version_id


async def reader(env: Env, kb_id: str | None = None) -> httpx.AsyncClient:
    client, user_id = await signed_in(env, f"reader-{uuid4().hex[:8]}@example.com", [])
    await grant(env, kb_id or env.kb_id, user_id)
    return client


async def file_openings(env: Env) -> list[tuple[str, str, dict[str, object]]]:
    rows = await env.harness.sql(
        "SELECT actor_user_id, target_id, details FROM audit_logs WHERE action = 'document.file_opened' "
        "ORDER BY created_at, id"
    )
    return [
        (str(actor), str(target), details if isinstance(details, dict) else json.loads(details))
        for actor, target, details in rows
    ]


async def test_a_reader_opens_the_original_pdf_with_isolating_headers(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    client = await reader(env)
    response = await client.get(url(document_id, version_id))
    assert response.status_code == 200, response.text
    assert response.content == PDF
    headers = response.headers
    assert headers["content-type"] == "application/pdf"
    assert headers["content-length"] == str(len(PDF))
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "private, no-store"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    csp = headers["content-security-policy"]
    assert csp.split(";")[0] == "sandbox"  # no allow-same-origin, no allow-scripts
    assert "default-src 'none'" in csp
    disposition = headers["content-disposition"]
    assert disposition.startswith("inline; ")
    assert "filename*=UTF-8''%D0%9F%D0%BE%D0%BB" in disposition
    assert disposition.isascii()


async def test_every_opening_is_audited_without_the_file_name(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    client, me = await signed_in(env, "auditor@example.com", [])
    await grant(env, env.kb_id, me)
    for _ in range(2):
        assert (await client.get(url(document_id, version_id))).status_code == 200
    openings = await file_openings(env)
    assert [(actor, target) for actor, target, _ in openings] == [(me, document_id)] * 2
    details = openings[0][2]
    assert details == {"version_id": version_id, "version_number": 1}
    assert FILENAME not in json.dumps(details, ensure_ascii=False)


async def test_the_viewer_says_whether_the_original_can_be_opened(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    _, [(chunk_id, _), *_] = await chunks_of(env, document_id)
    client = await reader(env)
    view = await client.get(f"/api/v1/documents/{document_id}/versions/{version_id}/chunks/{chunk_id}/view")
    assert view.status_code == 200, view.text
    assert view.json()["version"]["original_viewable"] is True


async def test_without_access_the_original_does_not_exist(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    stranger, _ = await signed_in(env, "stranger@example.com", ["member"])
    not_found(await stranger.get(url(document_id, version_id)))
    anonymous = env.harness.new_client()
    assert (await anonymous.get(url(document_id, version_id))).status_code == 401
    assert await file_openings(env) == []


async def test_the_original_is_served_only_for_its_own_document_and_version(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    other_kb = await create_kb(env, "Finance")
    secret_id, secret_version = await pdf_document(env, other_kb, "salaries.pdf")
    client = await reader(env)
    for doc, version in (
        (document_id, secret_version),  # a secret version through a readable document
        (secret_id, secret_version),
        (secret_id, version_id),
        (str(uuid4()), version_id),
        (document_id, str(uuid4())),
    ):
        not_found(await client.get(url(doc, version)))
    assert (await client.get(url(document_id, version_id))).status_code == 200
    assert (await client.get(url("nope", version_id))).status_code == 422


async def test_a_deleted_document_has_no_original(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    assert (await env.admin.delete(f"/api/v1/documents/{document_id}")).status_code == 204
    not_found(await env.admin.get(url(document_id, version_id)))


@pytest.mark.parametrize("status", ["failed", "deleted", "processing"])
async def test_only_kept_versions_have_an_original(env: Env, status: str) -> None:
    document_id, version_id = await pdf_document(env)
    await env.harness.sql("UPDATE document_versions SET status = :s WHERE id = :id", s=status, id=version_id)
    not_found(await env.admin.get(url(document_id, version_id)))


async def test_an_outdated_version_kept_by_retention_can_be_opened(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    await env.harness.sql("UPDATE document_versions SET status = 'outdated' WHERE id = :id", id=version_id)
    response = await env.admin.get(url(document_id, version_id))
    assert response.status_code == 200, response.text
    assert response.content == PDF


async def test_an_original_missing_from_storage_is_not_found(env: Env) -> None:
    document_id, version_id = await pdf_document(env)
    [(key,)] = await env.harness.sql(
        "SELECT storage_key FROM document_versions WHERE id = :id", id=version_id
    )
    await env.storage.delete(StorageArea.DOCUMENTS, StorageKey(key))
    not_found(await env.admin.get(url(document_id, version_id)))
    assert await file_openings(env) == []


async def test_other_formats_are_not_served(env: Env) -> None:
    document_id = await indexed(
        env, env.kb_id, "policy.md", b"# Policy\n\nTwenty eight days.", TextEmbedder()
    )
    version_id, _ = await chunks_of(env, document_id)
    response = await env.admin.get(url(document_id, version_id))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "original_not_viewable"
    assert await file_openings(env) == []

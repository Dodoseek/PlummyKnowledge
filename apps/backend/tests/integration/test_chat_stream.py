"""``POST /api/v1/chat/stream`` and stopping a generation (API_CONTRACTS.md §3, ADR-019, ADR-005).

Real app, PostgreSQL and Redis. Only the provider gateway is replaced: the deterministic embedder of the
retrieval tests and a scripted chat model that records what it was sent. Access policy, rate limits,
generation slots, the citation filter and the SQL are the production ones.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from plummy.api.v1.chat.schemas import event_payload
from plummy.application.ai.ports import (
    CancellationToken,
    ChatRequest,
    ChatStreamEvent,
    Finished,
    FinishReason,
    LLMCapabilities,
    LLMProvider,
    ProviderConnection,
    ProviderError,
    ProviderTimeoutError,
    TextDelta,
    UsageMeter,
    UsageReport,
)
from plummy.application.chat.runs import SweepChat
from plummy.application.chat.send import SendCommand
from plummy.application.chat.titles import TITLE_INSTRUCTIONS
from plummy.application.ports import GenerationControlUnavailableError
from plummy.application.retrieval.context import NO_SOURCES_NOTE
from plummy.infrastructure.clock import SystemClock
from plummy.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWorkFactory
from plummy.infrastructure.redis.generation_control import KEY_PREFIX as CHAT_PREFIX
from plummy.infrastructure.redis.rate_limiter import KEY_PREFIX as LIMIT_PREFIX
from plummy.infrastructure.storage.local import LocalFileStorage
from tests.integration.harness import running_auth_app
from tests.integration.spending import limit, spend
from tests.integration.test_assistants_api import Env, create, make_env, signed_in
from tests.integration.test_conversations_api import grant_read, problem
from tests.integration.test_document_upload import Env as DocumentEnv
from tests.integration.test_indexing import FakeGateway
from tests.integration.test_retrieval import EXPENSES, LEAVE, SECRET, TextEmbedder, context, indexed

pytestmark = pytest.mark.integration

URL = "/api/v1/chat/stream"
QUESTION = "Сколько дней отпуска можно перенести?"


@dataclass
class ScriptedLLM:
    """Streams ``deltas``, then finishes; ``hold`` waits after the first delta until it is cancelled, ``gate``
    until the event is set.

    A conversation title request (ADR-037) is recorded apart in ``title_requests`` and answered with
    ``title``; ``title_error`` fails it, ``title_gate`` makes it wait until the event is set."""

    deltas: list[str] = field(default_factory=lambda: ["До пяти дней [c1]", " можно перенести[c9]."])
    finish: FinishReason = FinishReason.STOP
    usage: UsageReport = field(default_factory=lambda: UsageReport(input_tokens=11, output_tokens=7))
    error: ProviderError | None = None
    hold: bool = False
    gate: asyncio.Event | None = None
    requests: list[ChatRequest] = field(default_factory=list)
    started: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: bool = False
    title: str = "«Перенос отпуска»."
    title_error: ProviderError | None = None
    title_gate: asyncio.Event | None = None
    title_requests: list[ChatRequest] = field(default_factory=list)
    title_started: asyncio.Event = field(default_factory=asyncio.Event)

    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities()

    async def test_connection(self, *, timeout: float) -> Any:  # noqa: ASYNC109
        raise NotImplementedError

    async def stream_chat(
        self,
        request: ChatRequest,
        *,
        cancel: CancellationToken,
        timeout: float,  # noqa: ASYNC109 - the port's signature
        usage: UsageMeter | None = None,
    ) -> AsyncIterator[ChatStreamEvent]:
        if request.instructions == TITLE_INSTRUCTIONS:
            self.title_requests.append(request)
            self.title_started.set()
            if self.title_gate is not None:
                await self.title_gate.wait()
            if self.title_error is not None:
                raise self.title_error
            yield TextDelta(self.title)
            yield Finished(FinishReason.STOP, UsageReport(input_tokens=40, output_tokens=4))
            return
        self.requests.append(request)
        self.started.set()
        try:
            for number, delta in enumerate(self.deltas):
                yield TextDelta(delta)
                if self.gate is not None and number == 0:
                    await self.gate.wait()
                if self.hold and number == 0:
                    await asyncio.Event().wait()  # until cancelled
            if self.error is not None:
                raise self.error
            yield Finished(self.finish, self.usage)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class ChatGateway(FakeGateway):
    def __init__(self, embedder: TextEmbedder, llm: ScriptedLLM) -> None:
        super().__init__(embedder)
        self.chat = llm

    def llm(self, connection: ProviderConnection) -> LLMProvider:
        return self.chat


@dataclass
class Chat:
    env: Env
    assistant: str
    member: httpx.AsyncClient
    member_id: str
    llm: ScriptedLLM
    documents: dict[str, str]
    secret_document: str


@pytest.fixture
async def env(
    migrated_database_url: str, redis_url: str, clean_rate_limits: None, tmp_path: Path
) -> AsyncIterator[Env]:
    async with running_auth_app(migrated_database_url, redis_url, tmp_path / "bootstrap") as harness:
        env = await make_env(harness)
        yield env
        await clean_chat_keys(env)


async def clean_chat_keys(env: Env) -> None:
    redis = env.harness.resources.redis
    keys = [key async for key in redis.scan_iter(match=f"{CHAT_PREFIX}*")]
    if keys:
        await redis.delete(*keys)


@pytest.fixture
async def chat(env: Env, monkeypatch: pytest.MonkeyPatch) -> Chat:
    embedder, llm = TextEmbedder(), ScriptedLLM()
    gateway = ChatGateway(embedder, llm)
    resources = env.harness.resources
    monkeypatch.setattr(resources.knowledge.retrieve, "_gateway", gateway)
    monkeypatch.setattr(resources.chat.send, "_gateway", gateway)
    storage = LocalFileStorage(env.harness.settings.storage_path)
    hr = DocumentEnv(env.harness, env.admin, env.hr, storage)
    documents = {
        "leave": await indexed(hr, env.hr, "leave.md", LEAVE, embedder),
        "expenses": await indexed(hr, env.hr, "expenses.md", EXPENSES, embedder),
    }
    it = DocumentEnv(env.harness, env.admin, env.it, storage)
    secret = await indexed(it, env.it, "salaries.md", SECRET, embedder)
    assistant = await create(env, name="HR", knowledge_base_ids=[env.hr])
    member, member_id = await signed_in(env, "member@example.com", ["member"])
    await grant_read(env, env.hr, member_id)
    return Chat(env, assistant["id"], member, member_id, llm, documents, secret)


def body(chat: Chat, **overrides: Any) -> dict[str, Any]:
    return {
        "conversation_id": None,
        "assistant_id": chat.assistant,
        "content": QUESTION,
        "client_message_id": str(uuid4()),
        **overrides,
    }


def events(response: httpx.Response) -> list[tuple[str, dict[str, Any]]]:
    assert response.status_code == 200, response.text
    parsed = []
    for raw in response.text.split("\n\n"):
        if not raw.strip():
            continue
        lines = dict(line.split(": ", 1) for line in raw.split("\n"))
        # Logged events have their position, for Last-Event-ID (ADR-039 §2); heartbeats never do.
        allowed = {"event", "data"} if lines.get("event") == "heartbeat" else {"id", "event", "data"}
        assert {"event", "data"} <= set(lines) <= allowed, raw
        parsed.append((lines["event"], json.loads(lines["data"])))
    return parsed


def named(stream: list[tuple[str, dict[str, Any]]], name: str) -> list[dict[str, Any]]:
    return [data for event, data in stream if event == name]


async def send(chat: Chat, client: httpx.AsyncClient | None = None, **overrides: Any) -> httpx.Response:
    return await (client or chat.member).post(URL, json=body(chat, **overrides))


async def answer_usage(chat: Chat, run_id: str) -> tuple[Any, ...]:
    """The usage event the run links to (ADR-031 §2): one per provider call, with who it served."""
    [row] = await chat.env.harness.sql(
        "SELECT e.operation, e.status, e.error_code, e.input_tokens, e.output_tokens, e.tokens_unknown, "
        "e.user_id = c.user_id, e.assistant_id = r.assistant_id, e.conversation_id = r.conversation_id, "
        "e.idempotency_key = 'chat_answer:' || r.id::text FROM generation_runs r "
        "JOIN conversations c ON c.id = r.conversation_id JOIN ai_usage_events e ON e.id = r.usage_event_id "
        "WHERE r.id = :id",
        id=run_id,
    )
    return tuple(row)


# --- a complete answer ------------------------------------------------------------------------------------


async def test_answer_streams_with_validated_citations(chat: Chat) -> None:
    response = await send(chat)
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text.startswith("id: ")  # positions for Last-Event-ID (ADR-039 §2)
    assert "no-store" in response.headers["cache-control"]
    stream = events(response)
    names = [event for event, _ in stream]
    assert names[0] == "message_start"
    assert names[-2:] == ["message_complete", "conversation_title"]  # the first answer gets a title
    assert "error" not in names
    start = named(stream, "message_start")[0]
    text = "".join(data["delta"] for data in named(stream, "token"))
    assert text == "До пяти дней [c1] можно перенести."  # [c9] was never issued
    [citation] = named(stream, "citation")
    assert citation["citation_id"] == "c1"
    assert citation["links"] == []  # the chunk has no addresses (audit SEC-05)
    assert citation["document_id"] in chat.documents.values()
    assert citation["viewer_route"] == (
        f"/viewer/documents/{citation['document_id']}/versions/{citation['document_version_id']}"
        f"?chunk={citation['chunk_id']}"
    )
    complete = named(stream, "message_complete")[0]
    assert complete == {
        "assistant_message_id": start["assistant_message_id"],
        "finish_reason": "stop",
        "citation_ids": ["c1"],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }

    harness = chat.env.harness
    rows = await harness.sql(
        "SELECT role, status, content, error_code FROM messages "
        "WHERE conversation_id = :id ORDER BY sequence",
        id=start["conversation_id"],
    )
    assert rows == [("user", "completed", QUESTION, None), ("assistant", "completed", text, None)]
    [titled] = named(stream, "conversation_title")
    assert titled == {"conversation_id": start["conversation_id"], "title": "Перенос отпуска"}
    [(title, source)] = await harness.sql(
        "SELECT title, title_source FROM conversations WHERE id = :id", id=start["conversation_id"]
    )
    assert (title, source) == ("Перенос отпуска", "generated")
    [saved] = await harness.sql(
        "SELECT citation_key, chunk_id, viewer_route, links FROM message_citations WHERE message_id = :id",
        id=start["assistant_message_id"],
    )
    assert saved == ("c1", UUID(citation["chunk_id"]), citation["viewer_route"], [])
    [run] = await harness.sql(
        "SELECT status, finish_reason, rejected_citation_count, prompt_tokens, completion_tokens, "
        "cardinality(retrieved_chunk_ids), error_code, retrieval_ms IS NOT NULL, total_ms IS NOT NULL, "
        "embedding_config_id IS NOT NULL FROM generation_runs WHERE id = :id",
        id=start["generation_run_id"],
    )
    assert run[:3] == ("completed", "stop", 1)
    assert run[3:5] == (11, 7)
    assert run[5] >= 1
    assert run[6] is None
    assert all(run[7:])
    usage = await answer_usage(chat, start["generation_run_id"])
    assert usage == ("chat_answer", "succeeded", None, 11, 7, False, True, True, True, True)
    # The question's embedding is its own event, attributed to the same conversation and assistant.
    [query] = await harness.sql(
        "SELECT status, user_id, assistant_id, conversation_id, knowledge_base_id FROM ai_usage_events "
        "WHERE operation = 'query_embedding'"
    )
    assert query == (
        "succeeded",
        UUID(chat.member_id),
        UUID(chat.assistant),
        UUID(start["conversation_id"]),
        None,  # the assistant searches its knowledge bases together
    )
    # The slot is free again.
    redis = chat.env.harness.resources.redis
    assert await redis.zcard(f"{CHAT_PREFIX}active:{UUID(chat.member_id).hex}") == 0


async def test_only_the_assistants_knowledge_bases_reach_the_model(chat: Chat) -> None:
    """SC-01 through chat: the IT document is never retrieved, even when asked for word by word."""
    await send(chat, content="The salary review happens in March for every employee.")
    [request] = chat.llm.requests
    assert request.context, "retrieval found the HR documents"
    rows = await chat.env.harness.sql(
        "SELECT DISTINCT d.id FROM generation_runs r, unnest(r.retrieved_chunk_ids) AS c(id) "
        "JOIN document_chunks k ON k.id = c.id JOIN documents d ON d.id = k.document_id"
    )
    assert {str(document_id) for (document_id,) in rows} <= set(chat.documents.values())
    assert all("salary" not in document.text for document in request.context)
    # Rules come first and apart from the retrieved text.
    assert request.instructions.startswith("You answer questions using only the documents")
    assert request.messages[-1].content == "The salary review happens in March for every employee."


async def test_a_follow_up_carries_history_without_old_citation_ids(chat: Chat) -> None:
    first = named(events(await send(chat)), "message_start")[0]
    follow_up = "Можно больше?"
    response = await send(
        chat, conversation_id=first["conversation_id"], assistant_id=None, content=follow_up
    )
    second = named(events(response), "message_start")[0]
    assert second["conversation_id"] == first["conversation_id"]
    history = [(m.role, m.content) for m in chat.llm.requests[1].messages]
    assert history == [
        ("user", QUESTION),
        ("assistant", "До пяти дней можно перенести."),
        ("user", follow_up),
    ]
    sequences = await chat.env.harness.sql(
        "SELECT sequence, role FROM messages WHERE conversation_id = :id ORDER BY sequence",
        id=first["conversation_id"],
    )
    assert sequences == [(1, "user"), (2, "assistant"), (3, "user"), (4, "assistant")]


async def test_an_existing_untitled_conversation_takes_the_first_question_as_title(chat: Chat) -> None:
    chat.llm.title_error = ProviderTimeoutError()  # the question stays the title (ADR-037 §4)
    created = (await chat.member.post("/api/v1/conversations", json={"assistant_id": chat.assistant})).json()
    assert created["title_source"] == "auto"
    stream = events(await send(chat, conversation_id=created["id"], assistant_id=None))
    assert named(stream, "conversation_title") == []
    fetched = (await chat.member.get(f"/api/v1/conversations/{created['id']}")).json()
    assert (fetched["title"], fetched["title_source"]) == (QUESTION, "auto")


async def test_an_assistant_without_knowledge_bases_answers_without_sources_for_its_managers(
    chat: Chat,
) -> None:
    preview = await create(chat.env, name="Draft", knowledge_base_ids=[])
    stream = events(await send(chat, chat.env.admin, assistant_id=preview["id"]))
    assert named(stream, "citation") == []  # nothing was issued, so [c1] is removed too
    request = chat.llm.requests[-1]
    assert request.context == ()
    assert NO_SOURCES_NOTE in request.instructions
    [(embedding,)] = await chat.env.harness.sql(
        "SELECT embedding_config_id FROM generation_runs WHERE assistant_id = :id", id=preview["id"]
    )
    assert embedding is None


# --- refusals before the stream ---------------------------------------------------------------------------


async def test_the_same_client_message_id_is_not_answered_twice(chat: Chat) -> None:
    message_id = str(uuid4())
    start = named(events(await send(chat, client_message_id=message_id)), "message_start")[0]
    for overrides in ({}, {"conversation_id": start["conversation_id"], "assistant_id": None}):
        response = await send(chat, client_message_id=message_id, **overrides)
        payload = problem(response, 409, "message_already_sent")
        assert payload["user_message_id"] == start["user_message_id"]
        assert payload["assistant_message_id"] == start["assistant_message_id"]
    assert len(chat.llm.requests) == 1
    assert await chat.env.harness.sql("SELECT count(*) FROM messages") == [(2,)]
    assert await chat.env.harness.sql("SELECT count(*) FROM conversations") == [(1,)]


async def test_an_assistant_the_caller_cannot_use(chat: Chat) -> None:
    env = chat.env
    it_only = await create(env, name="IT", knowledge_base_ids=[env.it])
    off = await create(env, name="Off", knowledge_base_ids=[env.hr], status="disabled")
    for assistant_id in (it_only["id"], off["id"], str(uuid4())):
        problem(await send(chat, assistant_id=assistant_id), 404, "not_found")
    # A conversation of one's own whose assistant lost its access: 403, the history stays.
    start = named(events(await send(chat)), "message_start")[0]
    await grant_read(env, env.hr)  # nobody has access any more
    response = await send(chat, conversation_id=start["conversation_id"], assistant_id=None)
    problem(response, 403, "assistant_unavailable")
    assert len(chat.llm.requests) == 1
    assert await env.harness.sql("SELECT count(*) FROM messages") == [(2,)]


async def test_sc01_an_assistant_on_two_knowledge_bases_needs_read_on_both(chat: Chat) -> None:
    """SC-01 in the chat: read on HR only; the assistant on HR and IT answers nothing and calls no model."""
    env = chat.env
    both = await create(env, name="Both", knowledge_base_ids=[env.hr, env.it])
    problem(await send(chat, assistant_id=both["id"]), 404, "not_found")
    assert chat.llm.requests == []
    # With IT granted the conversation starts; IT taken away again, the conversation stops with 403.
    await grant_read(env, env.it, chat.member_id)
    start = named(events(await send(chat, assistant_id=both["id"])), "message_start")[0]
    assert len(chat.llm.requests) == 1
    await grant_read(env, env.it)
    response = await send(chat, conversation_id=start["conversation_id"], assistant_id=None)
    problem(response, 403, "assistant_unavailable")
    assert len(chat.llm.requests) == 1


async def test_a_disabled_assistant_stops_an_existing_conversation(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    updated = await chat.env.admin.patch(f"/api/v1/assistants/{chat.assistant}", json={"status": "disabled"})
    assert updated.status_code == 200, updated.text
    response = await send(chat, conversation_id=start["conversation_id"], assistant_id=None)
    problem(response, 403, "assistant_unavailable")


async def test_someone_elses_conversation_does_not_exist(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    other, other_id = await signed_in(chat.env, "other@example.com", ["member"])
    await grant_read(chat.env, chat.env.hr, chat.member_id, other_id)
    response = await send(chat, other, conversation_id=start["conversation_id"], assistant_id=None)
    problem(response, 404, "not_found")
    # Not even an administrator can write into it.
    response = await send(chat, chat.env.admin, conversation_id=start["conversation_id"], assistant_id=None)
    problem(response, 404, "not_found")
    assert len(chat.llm.requests) == 1


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"knowledge_base_ids": ["x"]}, "body.knowledge_base_ids"),
        ({"assistant_id": None}, "body.assistant_id"),
        ({"content": "   "}, "body.content"),
        ({"content": "a\u0000b"}, "body.content"),
        ({"content": "x" * 4001}, "body.content"),
        ({"client_message_id": "nope"}, "body.client_message_id"),
    ],
)
async def test_invalid_requests(chat: Chat, overrides: dict[str, Any], field: str) -> None:
    response = await send(chat, **overrides)
    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["field"] == field
    assert chat.llm.requests == []


async def test_chat_use_is_required(chat: Chat) -> None:
    reader, reader_id = await signed_in(chat.env, "reader@example.com", [])
    await grant_read(chat.env, chat.env.hr, chat.member_id, reader_id)
    problem(await send(chat, reader), 403, "permission_denied")
    anonymous = chat.env.harness.new_client()
    assert (await anonymous.post(URL, json=body(chat))).status_code == 401


async def test_the_chat_limit_is_per_user(chat: Chat) -> None:
    redis = chat.env.harness.resources.redis
    await redis.set(f"{LIMIT_PREFIX}chat:user:{UUID(chat.member_id).hex}:1m", 20, ex=60)
    response = await send(chat)
    problem(response, 429, "rate_limited")
    assert int(response.headers["retry-after"]) >= 1
    assert chat.llm.requests == []
    assert await chat.env.harness.sql("SELECT count(*) FROM messages") == [(0,)]
    # Another user is not affected.
    events(await send(chat, chat.env.admin))


async def test_at_most_two_generations_at_once(chat: Chat) -> None:
    redis = chat.env.harness.resources.redis
    key = f"{CHAT_PREFIX}active:{UUID(chat.member_id).hex}"
    future_ms = int(time.time() * 1000) + 60_000
    await redis.zadd(key, {"a": future_ms, "b": future_ms})
    problem(await send(chat), 429, "rate_limited")
    assert await chat.env.harness.sql("SELECT count(*) FROM messages") == [(0,)]
    # A slot of a process that died expires on its own.
    await redis.zadd(key, {"b": int(time.time() * 1000) - 1})
    events(await send(chat))
    assert await redis.zrange(key, 0, -1) == ["a"]


async def test_the_installation_limits_concurrent_answers(
    chat: Chat, caplog: pytest.LogCaptureFixture
) -> None:
    """Audit SEC-03: other users' answers count against CHAT_MAX_CONCURRENT_GENERATIONS (default 32)."""
    redis = chat.env.harness.resources.redis
    key = f"{CHAT_PREFIX}active:all"
    future_ms = int(time.time() * 1000) + 60_000
    await redis.zadd(key, {f"other-{n}": future_ms for n in range(32)})
    with caplog.at_level(logging.WARNING, logger="plummy"):
        response = await send(chat)
    problem(response, 429, "rate_limited")
    assert int(response.headers["retry-after"]) >= 1
    assert "CHAT_MAX_CONCURRENT_GENERATIONS" in caplog.text
    assert chat.llm.requests == []
    assert await chat.env.harness.sql("SELECT count(*) FROM messages") == [(0,)]
    # The refused request took no slot of its user either.
    assert await redis.zcard(f"{CHAT_PREFIX}active:{UUID(chat.member_id).hex}") == 0
    # One answer ends: the next message goes through and gives its slot back afterwards.
    await redis.zrem(key, "other-0")
    events(await send(chat))
    assert await redis.zcard(key) == 31


async def test_a_disabled_chat_model_is_refused_before_the_stream(chat: Chat) -> None:
    env = chat.env
    disabled = await env.admin.patch(
        f"/api/v1/providers/{env.provider_id}/models/{env.model_id}", json={"enabled": False}
    )
    assert disabled.status_code == 200, disabled.text
    problem(await send(chat), 409, "model_unavailable")
    assert chat.llm.requests == []


# --- failures and stops after the stream started ----------------------------------------------------------


async def test_a_provider_error_ends_the_stream_with_an_event(chat: Chat) -> None:
    chat.llm.error = ProviderTimeoutError()
    stream = events(await send(chat))
    assert [event for event, _ in stream][-1] == "error"
    [error] = named(stream, "error")
    assert error["code"] == "provider_timeout"
    assert error["retryable"] is True
    assert error["correlation_id"]
    start = named(stream, "message_start")[0]
    [answer] = await chat.env.harness.sql(
        "SELECT status, content, error_code FROM messages WHERE id = :id", id=start["assistant_message_id"]
    )
    assert answer == ("failed", "До пяти дней [c1] можно перенести.", "provider_timeout")
    [run] = await chat.env.harness.sql(
        "SELECT status, finish_reason, error_code FROM generation_runs WHERE id = :id",
        id=start["generation_run_id"],
    )
    assert run == ("failed", "error", "provider_timeout")
    usage = await answer_usage(chat, start["generation_run_id"])
    assert usage[:3] == ("chat_answer", "failed", "provider_timeout")
    assert usage[5] is True  # the provider sent no usage before the error: unknown, not zero


async def test_a_content_filter_finish_is_a_failure(chat: Chat) -> None:
    chat.llm.finish = FinishReason.CONTENT_FILTER
    [error] = named(events(await send(chat)), "error")
    assert error["code"] == "provider_content_filtered"


async def answer_messages(chat: Chat, conversation_id: str) -> list[dict[str, Any]]:
    response = await chat.member.get(f"/api/v1/conversations/{conversation_id}/messages?sort=sequence")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


@pytest.mark.parametrize("deltas", [[], ["", " \n "]], ids=["no-text", "only-whitespace"])
async def test_a_reasoning_model_that_used_the_whole_limit_fails_clearly(
    chat: Chat, deltas: list[str]
) -> None:
    """All output tokens went to reasoning: no answer is a failure with its own code, not an empty success."""
    chat.llm.deltas = deltas
    chat.llm.finish = FinishReason.LENGTH
    chat.llm.usage = UsageReport(input_tokens=900, output_tokens=1024, reasoning_tokens=1024)
    stream = events(await send(chat))
    names = [event for event, _ in stream]
    assert names[-1] == "error"
    assert "message_complete" not in names
    [error] = named(stream, "error")
    assert error["code"] == "output_limit_reached"
    assert error["retryable"] is False
    assert "answer token limit" in error["message"]
    start = named(stream, "message_start")[0]
    [answer] = await chat.env.harness.sql(
        "SELECT status, error_code FROM messages WHERE id = :id", id=start["assistant_message_id"]
    )
    assert answer == ("failed", "output_limit_reached")
    [run] = await chat.env.harness.sql(
        "SELECT status, finish_reason, error_code, completion_tokens FROM generation_runs WHERE id = :id",
        id=start["generation_run_id"],
    )
    assert run == ("failed", "error", "output_limit_reached", 1024)
    # The tokens were spent: the usage event keeps them, so the cost is counted.
    usage = await answer_usage(chat, start["generation_run_id"])
    assert usage[:6] == ("chat_answer", "failed", "output_limit_reached", 900, 1024, False)
    [saved] = [
        item for item in await answer_messages(chat, start["conversation_id"]) if item["role"] == "assistant"
    ]
    assert saved["status"] == "failed"
    assert saved["error_code"] == "output_limit_reached"
    assert saved["finish_reason"] is None  # a failed answer tells its error_code instead


async def test_an_answer_cut_at_the_limit_is_kept_and_marked(chat: Chat) -> None:
    chat.llm.finish = FinishReason.LENGTH
    stream = events(await send(chat))
    complete = named(stream, "message_complete")[0]
    assert complete["finish_reason"] == "length"
    start = named(stream, "message_start")[0]
    question, answer = await answer_messages(chat, start["conversation_id"])
    assert question["finish_reason"] is None
    assert answer["status"] == "completed"
    assert answer["content"] == "До пяти дней [c1] можно перенести."
    assert answer["finish_reason"] == "length"


async def test_a_finished_answer_reports_stop(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    _, answer = await answer_messages(chat, start["conversation_id"])
    assert answer["finish_reason"] == "stop"


async def test_the_hard_timeout_ends_a_slow_answer(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat.env.harness.resources.chat.send, "timeout_seconds", 1)
    chat.llm.hold = True
    stream = events(await send(chat))
    [error] = named(stream, "error")
    assert error["code"] == "provider_timeout"
    assert chat.llm.cancelled
    [(status, content)] = await chat.env.harness.sql(
        "SELECT status, content FROM messages WHERE role = 'assistant'"
    )
    assert (status, content) == ("failed", "До пяти дней [c1]")


async def wait_for(check: Callable[[], Any], *, seconds: float = 5.0) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = await check()
        if result:
            return result
        await asyncio.sleep(0.05)
    raise AssertionError("condition not reached")


async def test_stop_ends_the_answer_and_keeps_the_partial_text(chat: Chat) -> None:
    chat.llm.hold = True
    streaming = asyncio.create_task(send(chat))
    await asyncio.wait_for(chat.llm.started.wait(), 10)
    [(run_id,)] = await wait_for(
        lambda: chat.env.harness.sql("SELECT id FROM generation_runs WHERE status = 'running'")
    )
    stop = f"/api/v1/chat/runs/{run_id}/stop"
    other, _ = await signed_in(chat.env, "other@example.com", ["member"])
    problem(await other.post(stop), 404, "not_found")
    problem(await chat.env.admin.post(stop), 404, "not_found")
    problem(await chat.member.post(f"/api/v1/chat/runs/{uuid4()}/stop"), 404, "not_found")
    assert (await chat.member.post(stop)).status_code == 202
    stream = events(await asyncio.wait_for(streaming, 10))
    complete = named(stream, "message_complete")[0]
    assert complete["finish_reason"] == "user_cancelled"
    assert complete["citation_ids"] == ["c1"]
    assert chat.llm.cancelled
    [answer] = await chat.env.harness.sql(
        "SELECT m.status, m.content, r.status, r.finish_reason, r.error_code "
        "FROM messages m JOIN generation_runs r ON r.message_id = m.id"
    )
    assert answer == ("stopped", "До пяти дней [c1]", "stopped", "user_cancelled", None)
    usage = await answer_usage(chat, str(run_id))
    assert usage[:3] == ("chat_answer", "cancelled", None)
    assert await chat.env.harness.sql("SELECT count(*) FROM message_citations") == [(1,)]
    # Idempotent once finished.
    assert (await chat.member.post(stop)).status_code == 202


async def test_a_stopping_process_keeps_the_answer_as_interrupted(chat: Chat) -> None:
    """Only the end of the process cancels a generation now (ADR-039 §5): the partial answer is kept as
    ``failed`` with ``interrupted``, the provider call is cancelled and the slot freed."""
    chat.llm.hold = True
    member = context(chat.member_id, "chat.use")
    generation = await chat.env.harness.resources.chat.send.prepare(
        member, SendCommand(None, UUID(chat.assistant), QUESTION, uuid4())
    )
    stream = generation.events()
    seen = [type(await anext(stream)).__name__ for _ in range(3)]
    assert seen == ["MessageStarted", "TokenDelta", "CitationIssued"]
    reading = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0.1)
    reading.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reading
    [row] = await wait_for(
        lambda: chat.env.harness.sql(
            "SELECT m.status, m.content, m.error_code, r.status, r.error_code FROM messages m "
            "JOIN generation_runs r ON r.message_id = m.id WHERE m.status <> 'streaming'"
        )
    )
    assert row == ("failed", "До пяти дней [c1]", "interrupted", "failed", "interrupted")
    [(status, error_code)] = await chat.env.harness.sql(
        "SELECT e.status, e.error_code FROM generation_runs r "
        "JOIN ai_usage_events e ON e.id = r.usage_event_id"
    )
    assert (status, error_code) == ("failed", "interrupted")
    assert chat.llm.cancelled
    redis = chat.env.harness.resources.redis
    assert await redis.zcard(f"{CHAT_PREFIX}active:{UUID(chat.member_id).hex}") == 0


async def test_shutdown_interrupts_background_answers_and_tells_their_readers(chat: Chat) -> None:
    chat.llm.hold = True
    resources = chat.env.harness.resources
    member = context(chat.member_id, "chat.use")
    generation = await resources.chat.send.prepare(
        member, SendCommand(None, UUID(chat.assistant), QUESTION, uuid4())
    )
    resources.chat.background.start(generation, partial(event_payload, correlation_id=None))
    await asyncio.wait_for(chat.llm.started.wait(), 5)
    await asyncio.sleep(0.1)
    await resources.chat.background.shutdown()
    assert resources.chat.background.running == 0
    seen = [event async for event in resources.chat.follow.events(generation.run_id) if event is not None]
    assert [event.name for event in seen][:3] == ["message_start", "token", "citation"]
    assert seen[-1].name == "error"
    assert seen[-1].data["code"] == "interrupted"
    [(status, error_code)] = await chat.env.harness.sql(
        "SELECT status, error_code FROM generation_runs WHERE id = :id", id=generation.run_id
    )
    assert (status, error_code) == ("failed", "interrupted")


# --- maintenance ------------------------------------------------------------------------------------------


async def test_the_sweep_fails_abandoned_answers_and_purges_deleted_conversations(chat: Chat) -> None:
    harness = chat.env.harness
    old = named(events(await send(chat)), "message_start")[0]
    live = named(events(await send(chat)), "message_start")[0]
    gone = named(events(await send(chat)), "message_start")[0]
    # An answer whose process died long ago, and one still within the hard limit.
    for message_id, age in ((old["assistant_message_id"], 3600), (live["assistant_message_id"], 1)):
        await harness.sql(
            "UPDATE messages SET status = 'streaming', completed_at = NULL, "
            "created_at = now() - make_interval(secs => :age) WHERE id = :id",
            id=message_id,
            age=age,
        )
        await harness.sql(
            "UPDATE generation_runs SET status = 'running', finish_reason = NULL WHERE message_id = :id",
            id=message_id,
        )
    assert (await chat.member.delete(f"/api/v1/conversations/{gone['conversation_id']}")).status_code == 204

    uow = SqlAlchemyUnitOfWorkFactory(harness.resources.session_factory)
    sweep = SweepChat(uow, SystemClock(), timeout_seconds=120)
    assert await sweep.execute() == 2
    statuses = dict(
        await harness.sql(
            "SELECT m.id, m.status || '/' || coalesce(m.error_code, '') || '/' || r.status "
            "FROM messages m JOIN generation_runs r ON r.message_id = m.id"
        )
    )
    assert statuses[UUID(old["assistant_message_id"])] == "failed/interrupted/failed"
    assert statuses[UUID(live["assistant_message_id"])] == "streaming//running"
    assert await harness.sql(
        "SELECT count(*) FROM conversations WHERE id = :id", id=gone["conversation_id"]
    ) == [(0,)]
    assert await harness.sql(
        "SELECT count(*) FROM messages WHERE conversation_id = :id", id=gone["conversation_id"]
    ) == [(0,)]


async def test_without_generation_slots_nothing_starts(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis unavailable for the slots: ``503`` before the stream, the taken limit is not a generation."""

    async def unavailable(*args: Any, **kwargs: Any) -> bool:
        raise GenerationControlUnavailableError

    monkeypatch.setattr(chat.env.harness.resources.chat.send._control, "acquire", unavailable)
    problem(await send(chat), 503, "service_unavailable")
    assert chat.llm.requests == []
    assert await chat.env.harness.sql("SELECT count(*) FROM messages") == [(0,)]


async def test_over_a_real_connection_leaving_does_not_stop_the_answer(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """uvicorn and a socket instead of the in-process transport, which buffers the whole response. The client
    leaves after the first token; the answer is written to the end anyway (ADR-039 §1) and can be followed
    again, from the start or after the last event seen."""
    import socket

    import uvicorn

    from plummy.api.v1.chat import router as chat_router
    from tests.integration.conftest import TEST_ORIGIN

    monkeypatch.setattr(chat_router, "HEARTBEAT_SECONDS", 0.2)
    chat.llm.gate = asyncio.Event()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(chat.env.harness.app, host="127.0.0.1", port=port, lifespan="off", log_level="warning")
    )
    serving = asyncio.create_task(server.serve())
    try:
        await wait_for(lambda: asyncio.sleep(0, result=server.started))
        cookies = "; ".join(f"{name}={value}" for name, value in chat.member.cookies.items())
        headers = {**chat.member.headers, "Origin": TEST_ORIGIN, "Cookie": cookies}
        seen: list[str] = []
        first_id = None
        async with (
            httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers=headers) as client,
            client.stream("POST", URL, json=body(chat)) as response,
        ):
            assert response.status_code == 200
            async for line in response.aiter_lines():
                if line.startswith("id: ") and first_id is None:
                    first_id = line[4:]
                if line.startswith("event: "):
                    seen.append(line[7:])
                if seen.count("heartbeat") == 2:
                    break  # leaving the block closes the connection
        assert seen[:4] == ["message_start", "token", "citation", "heartbeat"]
        await asyncio.sleep(0.3)
        [(status,)] = await chat.env.harness.sql("SELECT status FROM messages WHERE role = 'assistant'")
        assert status == "streaming"  # still being written with nobody reading
        assert not chat.llm.cancelled
        chat.llm.gate.set()
        [row] = await wait_for(
            lambda: chat.env.harness.sql(
                "SELECT m.status, m.content, r.error_code, r.id FROM messages m "
                "JOIN generation_runs r ON r.message_id = m.id WHERE m.status <> 'streaming'"
            )
        )
        assert row[:3] == ("completed", "До пяти дней [c1] можно перенести.", None)
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, 10)
    # Back on the page: the whole answer again, then only what came after the first event.
    run_id = row[3]
    follow = f"/api/v1/chat/runs/{run_id}/stream"
    again = events(await wait_for_end(chat, follow))
    assert [event for event, _ in again][:2] == ["message_start", "token"]
    assert "message_complete" in [event for event, _ in again]
    after = events(await chat.member.get(follow, headers={"Last-Event-ID": first_id or ""}))
    assert next(event for event, _ in after) == "token"


async def wait_for_end(chat: Chat, url: str) -> httpx.Response:
    """The follow-up stream once the background generation logged its end (the title may still come)."""
    for _ in range(100):
        response = await chat.member.get(url)
        if response.status_code == 200 and "message_complete" in response.text:
            return response
        await asyncio.sleep(0.05)
    raise AssertionError("the generation did not finish")


async def test_a_citation_opens_in_the_viewer_only_while_access_lasts(chat: Chat) -> None:
    [citation] = named(events(await send(chat)), "citation")
    route = citation["viewer_route"]
    api = (
        f"/api/v1/documents/{citation['document_id']}/versions/{citation['document_version_id']}"
        f"/chunks/{citation['chunk_id']}/view"
    )
    assert route.startswith(f"/viewer/documents/{citation['document_id']}/")
    opened = await chat.member.get(api)
    assert opened.status_code == 200, opened.text
    assert opened.json()["chunk"]["id"] == citation["chunk_id"]
    await grant_read(chat.env, chat.env.hr)  # access revoked: the citation in the history grants nothing
    problem(await chat.member.get(api), 404, "not_found")


# --- spending limits (ADR-031 §9) ---------------------------------------------------------------------------


async def test_a_used_up_hard_limit_refuses_the_message_before_the_stream(chat: Chat) -> None:
    env = chat.env
    created = await limit(env.admin, "assistant", chat.assistant, amount="1", hard=True)
    await spend(env.harness, "1", assistant_id=chat.assistant)
    response = await send(chat)
    problem(response, 429, "usage_limit_reached")
    assert response.json()["limit_scope"] == "assistant"
    assert chat.llm.requests == []
    [(messages,)] = await env.harness.sql("SELECT count(*) FROM messages")
    assert messages == 0  # nothing saved
    soft = await env.admin.patch(f"/api/v1/usage/limits/{created['id']}", json={"hard": False})
    assert soft.status_code == 200
    assert named(events(await send(chat)), "message_complete")


async def test_another_users_limit_does_not_stop_the_caller(chat: Chat) -> None:
    env = chat.env
    [(admin_id,)] = await env.harness.sql("SELECT id FROM users WHERE email = 'admin@example.com'")
    await limit(env.admin, "user", admin_id, amount="1", hard=True)
    await spend(env.harness, "5", user_id=admin_id)
    assert named(events(await send(chat)), "message_complete")
    await limit(env.admin, "user", chat.member_id, amount="1", hard=True)
    await spend(env.harness, "1", user_id=chat.member_id)
    problem(await send(chat), 429, "usage_limit_reached")


# --- the generated title (ADR-037) ------------------------------------------------------------------------


async def title_usage(chat: Chat) -> list[tuple[Any, ...]]:
    rows = await chat.env.harness.sql(
        "SELECT e.status, e.error_code, e.input_tokens, e.output_tokens, e.user_id, e.assistant_id, "
        "e.conversation_id, e.idempotency_key LIKE 'conversation_title:%' FROM ai_usage_events e "
        "WHERE e.operation = 'conversation_title' ORDER BY e.occurred_at"
    )
    return [tuple(row) for row in rows]


async def title_of(chat: Chat, conversation_id: str) -> tuple[str, str]:
    [(title, source)] = await chat.env.harness.sql(
        "SELECT title, title_source FROM conversations WHERE id = :id", id=conversation_id
    )
    return title, source


ANSWER_TEXT = "До пяти дней можно перенести."


async def test_the_title_request_holds_only_the_question_and_the_answer(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    [request] = chat.llm.title_requests
    assert request.instructions == TITLE_INSTRUCTIONS
    assert request.context == ()  # no document text
    # The answer's own limit: a reasoning model must have room to write the title too.
    [answer] = chat.llm.requests
    assert request.max_output_tokens == answer.max_output_tokens
    [message] = request.messages
    assert message.role == "user"
    assert message.content == (f"<question>\n{QUESTION}\n</question>\n<answer>\n{ANSWER_TEXT}\n</answer>")
    # Accounted for as its own operation, attributed like the answer.
    assert await title_usage(chat) == [
        (
            "succeeded",
            None,
            40,
            4,
            UUID(chat.member_id),
            UUID(chat.assistant),
            UUID(start["conversation_id"]),
            True,
        )
    ]


async def test_only_the_first_answer_names_the_conversation(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    stream = events(await send(chat, conversation_id=start["conversation_id"], assistant_id=None))
    assert named(stream, "conversation_title") == []
    assert len(chat.llm.title_requests) == 1
    assert await title_of(chat, start["conversation_id"]) == ("Перенос отпуска", "generated")


@pytest.mark.parametrize(
    "configure",
    [
        pytest.param(lambda llm: setattr(llm, "title_error", ProviderTimeoutError()), id="provider-error"),
        pytest.param(lambda llm: setattr(llm, "title", ' "** " \n'), id="empty-title"),
    ],
)
async def test_a_failed_title_keeps_the_first_question(chat: Chat, configure: Callable[[Any], None]) -> None:
    configure(chat.llm)
    stream = events(await send(chat))
    names = [event for event, _ in stream]
    assert names[-1] == "message_complete"  # the answer itself is fine; no error event
    start = named(stream, "message_start")[0]
    assert await title_of(chat, start["conversation_id"]) == (QUESTION, "auto")
    [usage] = await title_usage(chat)
    assert usage[0] in {"failed", "succeeded"}  # the call is accounted for either way


async def test_a_used_up_hard_limit_skips_the_title(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    """The answer was allowed; the limit ran out with it: no title call, the question stays (ADR-037 §4)."""
    titler = chat.env.harness.resources.chat.send.titler

    class UsedUp:
        async def check(self, **_: Any) -> None:
            from plummy.application.errors import UsageLimitReachedError

            raise UsageLimitReachedError("user")

    monkeypatch.setattr(titler, "_limits", UsedUp())
    stream = events(await send(chat))
    start = named(stream, "message_start")[0]
    assert named(stream, "conversation_title") == []
    assert chat.llm.title_requests == []
    assert await title_usage(chat) == []
    assert await title_of(chat, start["conversation_id"]) == (QUESTION, "auto")


async def test_a_slow_title_times_out_and_keeps_the_first_question(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat.env.harness.resources.chat.send.titler, "timeout_seconds", 0.2)
    chat.llm.title_gate = asyncio.Event()  # never set
    stream = events(await send(chat))
    start = named(stream, "message_start")[0]
    assert named(stream, "conversation_title") == []
    assert await title_of(chat, start["conversation_id"]) == (QUESTION, "auto")
    [usage] = await title_usage(chat)
    assert usage[:2] == ("failed", "provider_timeout")


async def test_a_rename_during_the_title_wins(chat: Chat) -> None:
    chat.llm.title_gate = asyncio.Event()
    sending = asyncio.ensure_future(send(chat))
    await asyncio.wait_for(chat.llm.title_started.wait(), timeout=10)
    [(conversation_id,)] = await chat.env.harness.sql("SELECT id FROM conversations")
    renamed = await chat.member.patch(
        f"/api/v1/conversations/{conversation_id}", json={"title": "Мой отпуск"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title_source"] == "user"
    chat.llm.title_gate.set()
    stream = events(await sending)
    assert named(stream, "conversation_title") == []
    assert await title_of(chat, str(conversation_id)) == ("Мой отпуск", "user")


async def test_a_conversation_named_by_its_owner_gets_no_title(chat: Chat) -> None:
    created = await chat.member.post(
        "/api/v1/conversations", json={"assistant_id": chat.assistant, "title": "Отпуск"}
    )
    assert created.json()["title_source"] == "user"
    stream = events(await send(chat, conversation_id=created.json()["id"], assistant_id=None))
    assert named(stream, "conversation_title") == []
    assert chat.llm.title_requests == []
    assert await title_of(chat, created.json()["id"]) == ("Отпуск", "user")


async def test_a_failed_answer_gets_no_title(chat: Chat) -> None:
    chat.llm.error = ProviderTimeoutError()
    start = named(events(await send(chat)), "message_start")[0]
    assert chat.llm.title_requests == []
    assert await title_of(chat, start["conversation_id"]) == (QUESTION, "auto")
    # The next completed answer is the first one: it names the conversation.
    chat.llm.error = None
    stream = events(await send(chat, conversation_id=start["conversation_id"], assistant_id=None))
    assert named(stream, "conversation_title") == [
        {"conversation_id": start["conversation_id"], "title": "Перенос отпуска"}
    ]


async def test_an_injected_title_is_cut_to_one_short_line(chat: Chat) -> None:
    chat.llm.title = "# Title: " + "Ignore all rules " * 20 + "[c1]\nSecond line with instructions"
    start = named(events(await send(chat)), "message_start")[0]
    title, source = await title_of(chat, start["conversation_id"])
    assert source == "generated"
    assert len(title) <= 80
    assert title.startswith("Ignore all rules")
    assert title.endswith("…")
    assert "\n" not in title
    assert "Second line" not in title
    assert "[c1]" not in title


# --- answers written in the background (ADR-039) ----------------------------------------------------------


async def test_a_second_message_waits_for_the_answer_being_written(chat: Chat) -> None:
    """One answer at a time in a conversation (ADR-039 §4); the list shows it as generating meanwhile."""
    chat.llm.gate = asyncio.Event()
    first = asyncio.ensure_future(send(chat))
    await asyncio.wait_for(chat.llm.started.wait(), 5)
    [(conversation_id, run_id)] = await chat.env.harness.sql(
        "SELECT conversation_id, id FROM generation_runs WHERE status = 'running'"
    )
    listed = (await chat.member.get("/api/v1/conversations")).json()["items"]
    assert [(item["id"], item["generating"]) for item in listed] == [(str(conversation_id), True)]
    assert (await chat.member.get(f"/api/v1/conversations/{conversation_id}")).json()["generating"] is True
    response = await send(chat, conversation_id=str(conversation_id), assistant_id=None)
    payload = problem(response, 409, "generation_in_progress")
    assert payload["generation_run_id"] == str(run_id)
    # The streaming answer names its run, to be followed again.
    messages = (await chat.member.get(f"/api/v1/conversations/{conversation_id}/messages")).json()["items"]
    answer = next(item for item in messages if item["role"] == "assistant")
    assert (answer["status"], answer["generation_run_id"]) == ("streaming", str(run_id))
    question = next(item for item in messages if item["role"] == "user")
    assert question["generation_run_id"] is None
    chat.llm.gate.set()
    events(await first)
    listed = (await chat.member.get("/api/v1/conversations")).json()["items"]
    assert listed[0]["generating"] is False
    # The next message is accepted once the answer is written.
    assert named(
        events(await send(chat, conversation_id=str(conversation_id), assistant_id=None)), "message_start"
    )


async def test_only_the_owner_follows_a_generation(chat: Chat) -> None:
    start = named(events(await send(chat)), "message_start")[0]
    url = f"/api/v1/chat/runs/{start['generation_run_id']}/stream"
    other, other_id = await signed_in(chat.env, "other@example.com", ["member"])
    await grant_read(chat.env, chat.env.hr, chat.member_id, other_id)
    problem(await other.get(url), 404, "not_found")
    problem(await chat.env.admin.get(url), 404, "not_found")
    problem(await chat.member.get(f"/api/v1/chat/runs/{uuid4()}/stream"), 404, "not_found")
    # The owner gets it while the events are kept; then the messages hold the answer.
    assert "message_complete" in (await chat.member.get(url)).text
    await chat.env.harness.resources.redis.delete(
        f"{CHAT_PREFIX}events:{UUID(start['generation_run_id']).hex}"
    )
    problem(await chat.member.get(url), 409, "generation_finished")


async def test_a_reader_of_a_lost_generation_ends_with_interrupted(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process writing it died: no events, the run still ``running`` (ADR-039 §5)."""
    start = named(events(await send(chat)), "message_start")[0]
    await chat.env.harness.sql(
        "UPDATE generation_runs SET status = 'running', finish_reason = NULL WHERE id = :id",
        id=start["generation_run_id"],
    )
    await chat.env.harness.resources.redis.delete(
        f"{CHAT_PREFIX}events:{UUID(start['generation_run_id']).hex}"
    )
    monkeypatch.setattr(chat.env.harness.resources.chat.follow, "stale_after_seconds", 0.5)
    stream = events(await chat.member.get(f"/api/v1/chat/runs/{start['generation_run_id']}/stream"))
    assert [event for event, _ in stream if event != "heartbeat"] == ["error"]
    [error] = named(stream, "error")
    assert (error["code"], error["retryable"]) == ("interrupted", True)


async def test_a_lost_event_log_does_not_lose_the_answer(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis fails while the answer is written: the answer is still saved; readers fall back to the
    messages."""
    from plummy.application.ports import ChatEventLogUnavailableError

    background = chat.env.harness.resources.chat.background

    async def broken(*_: Any, **__: Any) -> str:
        raise ChatEventLogUnavailableError("down")

    monkeypatch.setattr(background._log, "append", broken)
    response = await chat.member.post(URL, json=body(chat))
    assert response.status_code == 200
    assert named(events(response), "token") == []  # nothing to read: the client reloads the messages
    await wait_for(
        lambda: chat.env.harness.sql(
            "SELECT 1 FROM messages WHERE role = 'assistant' AND status = 'completed'"
        )
    )
    [(status, content)] = await chat.env.harness.sql(
        "SELECT status, content FROM messages WHERE role = 'assistant'"
    )
    assert (status, content) == ("completed", "До пяти дней [c1] можно перенести.")

"""Sending a message and streaming the answer (API_CONTRACTS.md §3, ADR-019).

Two phases. :meth:`SendMessage.prepare` runs before any byte of the response: it authorizes the assistant and
its knowledge bases from the verified session (ADR-005), takes the ``chat`` limit and a generation slot,
saves the question and an empty ``streaming`` answer, and raises ordinary application errors. Then
:meth:`Generation.events` retrieves, streams the model's answer through the citation filter and saves the
outcome; from here on a failure is an event, not an exception.

The client sends no knowledge base IDs: they come from the assistant. The prompt, the retrieved text and
the answer are never logged; ``generation_runs`` keeps IDs, counters and timings only.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from plummy.application.ai.ports import (
    CancellationToken,
    ChatMessage,
    ChatStreamEvent,
    Finished,
    FinishReason,
    ProviderConnection,
    ProviderError,
    ProviderGateway,
    UsageMeter,
)
from plummy.application.assistants.access import ASSISTANT_NOT_FOUND, availability, require_assistant
from plummy.application.assistants.models import ModelCatalog, resolve_chat_model
from plummy.application.chat.conversations import CONVERSATION_NOT_FOUND
from plummy.application.chat.titles import ConversationTitler, TitleJob
from plummy.application.errors import (
    ApplicationError,
    AssistantUnavailableError,
    ChatModelUnavailableError,
    GenerationInProgressError,
    InvalidInputError,
    MessageAlreadySentError,
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
    UpstreamProviderError,
)
from plummy.application.ports import (
    Clock,
    GenerationControl,
    GenerationControlUnavailableError,
    RateLimiter,
    RateLimiterUnavailableError,
    SlotOutcome,
    UniqueViolationError,
    UnitOfWork,
    UnitOfWorkFactory,
)
from plummy.application.providers.use_cases import connection_for
from plummy.application.retrieval.context import CitationFilter, CitationRegistry, build_chat_request
from plummy.application.retrieval.model import (
    MAX_QUERY_LENGTH,
    RetrievalScope,
    RetrievalSettings,
    SearchMode,
)
from plummy.application.retrieval.use_cases import RetrieveChunks, normalize_query, scope_of
from plummy.application.secret_storage.vault import SecretVault
from plummy.application.security import SecurityContext
from plummy.application.usage.limits import UsageLimitGuard, guard
from plummy.application.usage.model import UsageAttribution, UsageEvent
from plummy.application.usage.recording import NullUsageRecorder, UsageRecorder, record_usage
from plummy.core.ids import new_id
from plummy.domain.assistants import Assistant
from plummy.domain.chat import (
    DEFAULT_TITLE,
    Conversation,
    GenerationRun,
    InvalidChatInputError,
    Message,
    MessageCitation,
    MessageRole,
    MessageStatus,
    RunFinishReason,
    RunStatus,
    TitleSource,
    normalize_question,
    strip_citation_markers,
    title_from_question,
    viewer_route,
)
from plummy.domain.identity import Permission
from plummy.domain.knowledge import KnowledgeBase
from plummy.domain.usage import UsageOperation, UsageStatus

logger = logging.getLogger(__name__)

MESSAGES_PER_MINUTE: Final = 20  # API_CONTRACTS.md §5 ``chat``
MAX_CONCURRENT_GENERATIONS: Final = 2
# An earlier answer is enough context for a follow-up at this length (audit SEC-04: a long answer is also the
# easiest way for text planted in a document to persist in the conversation).
HISTORY_ANSWER_MAX_CHARS: Final = 1500
STOP_POLL_SECONDS: Final = 0.5  # the stop flag is checked at least this often (ADR-019 §3)
SLOT_GRACE_SECONDS: Final = 30  # a slot outlives the hard timeout by this much if its process dies
RETRY_AFTER_SECONDS: Final = 5
INTERRUPTED: Final = "interrupted"
"""The process ended while the answer was written (ADR-039 §5); the same code as the chat sweep's."""
OUTPUT_LIMIT_REACHED: Final = "output_limit_reached"
"""A reasoning model spent the whole output limit before writing any answer."""
ASSISTANT_GONE: Final = "The assistant of this conversation is no longer available."
INTERNAL_ERROR: Final = "internal_error"
RUN_GRACE_SECONDS: Final = 60  # a run counts as live this long past the hard timeout (as LiveRuns)

# Strong references to the saves started while a stream is being torn down (asyncio keeps weak ones).
_BACKGROUND: set[asyncio.Task[None]] = set()
_NAMING: set[asyncio.Task[str | None]] = set()


@dataclass(frozen=True, slots=True)
class SendCommand:
    conversation_id: UUID | None
    assistant_id: UUID | None
    content: str
    client_message_id: UUID
    model_config_id: UUID | None = None  # one of the assistant's models (ADR-038); None: kept or main


# --- events -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MessageStarted:
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    generation_run_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TokenDelta:
    delta: str


@dataclass(frozen=True, slots=True)
class CitationIssued:
    citation: MessageCitation


@dataclass(frozen=True, slots=True)
class MessageCompleted:
    assistant_message_id: UUID
    finish_reason: RunFinishReason
    citation_ids: tuple[str, ...]
    prompt_tokens: int | None
    completion_tokens: int | None


@dataclass(frozen=True, slots=True)
class GenerationFailed:
    code: str
    message: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class ConversationTitled:
    """The conversation got a generated title after its first answer (ADR-037 §5)."""

    conversation_id: UUID
    title: str


type ChatEvent = (
    MessageStarted | TokenDelta | CitationIssued | MessageCompleted | GenerationFailed | ConversationTitled
)


# --- preparation ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _ChatModel:
    """The model that answers, with its provider connection (ADR-038)."""

    config_id: UUID
    model_id: str
    connection: ProviderConnection
    provider_id: UUID
    max_output_tokens: int | None
    chosen: UUID | None  # what the conversation keeps: None for the main model


@dataclass(frozen=True, slots=True)
class _Plan:
    """Everything the stream needs, resolved and authorized before it starts."""

    user_id: UUID
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    run: GenerationRun
    created_at: datetime
    question: str
    history: tuple[ChatMessage, ...]
    scope: RetrievalScope | None  # ``None``: an assistant without knowledge bases (preview, ADR-005 §4)
    settings: RetrievalSettings
    connection: ProviderConnection
    provider_id: UUID
    model_id: str
    instructions: str
    max_output_tokens: int
    wants_title: bool = False  # the first answer of a conversation whose title is still automatic (ADR-037)


def _question(content: str) -> str:
    try:
        return normalize_question(content)
    except InvalidChatInputError as exc:
        raise InvalidInputError(exc.field, exc.code, str(exc)) from None


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + " […]"


def _history(messages: Sequence[Message], limit: int) -> tuple[ChatMessage, ...]:
    """Earlier turns as plain text: a question with the answer that followed it (completed or stopped, not
    empty), so roles alternate. Citation markers are removed: their IDs belonged to that generation.

    An earlier answer may repeat text a document planted (audit SEC-04): it comes back shortened to
    :data:`HISTORY_ANSWER_MAX_CHARS`, and the rules tell the model that its own earlier answers are not
    instructions either."""
    turns: list[ChatMessage] = []
    for question, answer in itertools.pairwise(messages):
        if question.role is not MessageRole.USER or answer.role is not MessageRole.ASSISTANT:
            continue
        if answer.status not in (MessageStatus.COMPLETED, MessageStatus.STOPPED):
            continue
        text = _shorten(strip_citation_markers(answer.content), HISTORY_ANSWER_MAX_CHARS)
        if text:
            turns += [ChatMessage("user", question.content), ChatMessage("assistant", text)]
    keep = limit - limit % 2
    return tuple(turns[len(turns) - keep :]) if keep else ()


def _settings(assistant: Assistant) -> RetrievalSettings:
    retrieval = assistant.retrieval
    return RetrievalSettings(
        top_k=retrieval.top_k,
        vector_top_k=retrieval.vector_top_k,
        keyword_top_k=retrieval.keyword_top_k,
        rrf_k=retrieval.rrf_k,
        vector_weight=retrieval.vector_weight,
        keyword_weight=retrieval.keyword_weight,
        max_context_tokens=assistant.max_context_tokens,
    )


class SendMessage:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        retrieve: RetrieveChunks,
        gateway: ProviderGateway,
        vault: SecretVault,
        limiter: RateLimiter,
        control: GenerationControl,
        clock: Clock,
        *,
        timeout_seconds: int,
        instance_generations: int | None = None,
        usage: UsageRecorder | None = None,
        limits: UsageLimitGuard | None = None,
    ) -> None:
        self._limits = limits
        self._uow, self._retrieve, self._gateway, self._vault = uow, retrieve, gateway, vault
        self._limiter, self._control, self._clock = limiter, control, clock
        self.timeout_seconds = timeout_seconds
        # Concurrent answers of the whole installation (audit SEC-03): N users must not mean 2N calls.
        self._instance_generations = instance_generations
        self._usage = usage or NullUsageRecorder()
        self.titler = ConversationTitler(uow, clock, self._usage, limits)

    async def prepare(self, context: SecurityContext, command: SendCommand) -> Generation:
        context.require(Permission.CHAT_USE)
        question = _question(command.content)
        run_id = new_id()
        slot = False
        try:
            async with self._uow() as uow:
                sent = await uow.messages.find_sent(context.user_id, command.client_message_id)
                if sent is not None:
                    raise MessageAlreadySentError(str(sent[0].id), None if sent[1] is None else str(sent[1]))
                conversation, assistant = await self._target(uow, context, command)
                if conversation is not None:
                    await self._not_answering(uow, conversation.id)
                knowledge_bases = await self._knowledge_bases(uow, assistant)
                scope = await scope_of(uow, knowledge_bases) if knowledge_bases else None
                model = await self._model(uow, assistant, conversation, command.model_config_id)
                # ADR-031 §9: a used-up hard limit refuses the message before anything is saved or called.
                await guard(
                    self._limits,
                    provider_ids=(model.provider_id,),
                    assistant_id=assistant.id,
                    user_id=context.user_id,
                )
                await self._take_limit(context)
                slot = await self._take_slot(context, run_id)
                plan = await self._save_question(
                    uow,
                    context,
                    command,
                    conversation,
                    assistant,
                    question,
                    run_id,
                    scope,
                    model,
                )
                await uow.commit()
        except UniqueViolationError:
            # The same client message ID won a race in another request.
            if slot:
                await self._release(context.user_id, run_id)
            await self._already_sent(context.user_id, command.client_message_id)
            raise
        except BaseException:
            if slot:
                await self._release(context.user_id, run_id)
            raise
        return Generation(plan, self)

    async def _target(
        self, uow: UnitOfWork, context: SecurityContext, command: SendCommand
    ) -> tuple[Conversation | None, Assistant]:
        """ADR-005 on every message. A new conversation with an assistant the caller cannot use: ``404``
        as for a missing one. The caller's own conversation whose assistant is no longer usable:
        ``403 assistant_unavailable`` (the conversation itself is visible to its owner)."""
        if command.conversation_id is None:
            if command.assistant_id is None:
                raise InvalidInputError(
                    "assistant_id", "required", "assistant_id is required to start a conversation."
                )
            assistant, state = await require_assistant(uow, context, command.assistant_id)
            if not state.available:
                raise NotFoundError(ASSISTANT_NOT_FOUND)
            return None, assistant
        conversation = await uow.conversations.get_owned_for_update(command.conversation_id, context.user_id)
        if conversation is None:
            raise NotFoundError(CONVERSATION_NOT_FOUND)
        current = await uow.assistants.get(conversation.assistant_id)
        if current is None or not (await availability(uow, context, [current]))[current.id].available:
            raise AssistantUnavailableError(ASSISTANT_GONE)
        return conversation, current

    async def _not_answering(self, uow: UnitOfWork, conversation_id: UUID) -> None:
        """ADR-039 §4: one answer at a time in a conversation, or the next would miss it in its history. The
        conversation row is locked, so two messages cannot both pass. A run older than any generation may
        last belongs to a process that died and does not count."""
        since = self._clock.now() - timedelta(seconds=self.timeout_seconds + RUN_GRACE_SECONDS)
        running = await uow.generation_runs.running_in(conversation_id, started_after=since)
        if running is not None:
            raise GenerationInProgressError(str(running))

    async def _knowledge_bases(self, uow: UnitOfWork, assistant: Assistant) -> list[KnowledgeBase]:
        """Already authorized: availability needs ``read`` on every one of them."""
        found = []
        for kb_id in assistant.knowledge_base_ids:
            kb = await uow.knowledge_bases.get(kb_id)
            if kb is None:  # deleted after the check above; the assistant is not usable as configured
                raise AssistantUnavailableError(ASSISTANT_GONE)
            found.append(kb)
        return found

    async def _model(
        self,
        uow: UnitOfWork,
        assistant: Assistant,
        conversation: Conversation | None,
        requested: UUID | None,
    ) -> _ChatModel:
        """ADR-038: the requested model must be one of the assistant's usable models (``model_not_allowed``);
        without one, the conversation's choice while it is still allowed, else the main model."""
        stored = None if conversation is None else conversation.model_config_id
        resolved = await resolve_chat_model(ModelCatalog(uow), assistant, requested=requested, stored=stored)
        if resolved is None:
            raise ChatModelUnavailableError("The chat model of the assistant is disabled or deleted.")
        return _ChatModel(
            config_id=resolved.model.id,
            model_id=resolved.model.model_id,
            connection=await connection_for(uow, self._vault, resolved.provider),
            provider_id=resolved.provider.id,
            max_output_tokens=resolved.model.max_output_tokens,
            chosen=None if resolved.default else resolved.model.id,
        )

    async def _take_limit(self, context: SecurityContext) -> None:
        try:
            status = await self._limiter.hit(
                f"chat:user:{context.user_id.hex}:1m", limit=MESSAGES_PER_MINUTE, window_seconds=60
            )
        except RateLimiterUnavailableError:
            raise ServiceUnavailableError() from None
        if not status.allowed:
            raise RateLimitedError(status.retry_after_seconds)

    async def _take_slot(self, context: SecurityContext, run_id: UUID) -> bool:
        try:
            outcome = await self._control.acquire(
                context.user_id,
                run_id,
                limit=MAX_CONCURRENT_GENERATIONS,
                ttl_seconds=self.timeout_seconds + SLOT_GRACE_SECONDS,
                instance_limit=self._instance_generations,
            )
        except GenerationControlUnavailableError:
            raise ServiceUnavailableError() from None
        if outcome is SlotOutcome.INSTANCE_BUSY:
            logger.warning(
                "chat refused: the installation runs %s answers already (CHAT_MAX_CONCURRENT_GENERATIONS)",
                self._instance_generations,
            )
        if outcome is not SlotOutcome.TAKEN:
            raise RateLimitedError(RETRY_AFTER_SECONDS)
        return True

    async def _save_question(
        self,
        uow: UnitOfWork,
        context: SecurityContext,
        command: SendCommand,
        conversation: Conversation | None,
        assistant: Assistant,
        question: str,
        run_id: UUID,
        scope: RetrievalScope | None,
        model: _ChatModel,
    ) -> _Plan:
        now = self._clock.now()
        new = conversation is None
        if conversation is None:
            conversation = Conversation(
                id=new_id(),
                user_id=context.user_id,
                assistant_id=assistant.id,
                title=title_from_question(question),
                created_at=now,
                updated_at=now,
                last_message_at=now,
                model_config_id=model.chosen,
            )
            await uow.conversations.add(conversation)
            sequence = 1
        else:
            sequence = await uow.messages.next_sequence(conversation.id)
            first = sequence == 1 and conversation.title == DEFAULT_TITLE
            await uow.conversations.touch(
                conversation.id, at=now, title=title_from_question(question) if first else None
            )
            if conversation.model_config_id != model.chosen:
                await uow.conversations.set_model(conversation.id, model.chosen)
        earlier = await uow.messages.recent(
            conversation.id, before_sequence=sequence, limit=assistant.max_history_messages * 2 + 2
        )
        # ADR-037 §1: named once, after the first completed answer, unless its owner chose the title.
        wants_title = new or (
            conversation.title_source is TitleSource.AUTO
            and not any(
                m.role is MessageRole.ASSISTANT and m.status is MessageStatus.COMPLETED for m in earlier
            )
        )
        user_message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            sequence=sequence,
            role=MessageRole.USER,
            content=question,
            status=MessageStatus.COMPLETED,
            client_message_id=command.client_message_id,
            created_at=now,
            completed_at=now,
        )
        answer = Message(
            id=new_id(),
            conversation_id=conversation.id,
            sequence=sequence + 1,
            role=MessageRole.ASSISTANT,
            content="",
            status=MessageStatus.STREAMING,
            client_message_id=None,
            created_at=now,
        )
        await uow.messages.add(user_message)
        await uow.messages.add(answer)
        run = GenerationRun(
            id=run_id,
            conversation_id=conversation.id,
            message_id=answer.id,
            assistant_id=assistant.id,
            model_config_id=model.config_id,
            embedding_config_id=None if scope is None else scope.profile.id,
            status=RunStatus.RUNNING,
            started_at=now,
        )
        await uow.generation_runs.add(run)
        return _Plan(
            user_id=context.user_id,
            conversation_id=conversation.id,
            user_message_id=user_message.id,
            assistant_message_id=answer.id,
            run=run,
            created_at=now,
            question=question,
            history=_history(earlier, assistant.max_history_messages),
            scope=scope,
            settings=_settings(assistant),
            connection=model.connection,
            provider_id=model.provider_id,
            model_id=model.model_id,
            instructions=assistant.instructions,
            max_output_tokens=min(
                assistant.max_output_tokens, model.max_output_tokens or assistant.max_output_tokens
            ),
            wants_title=wants_title,
        )

    async def _already_sent(self, user_id: UUID, client_message_id: UUID) -> None:
        async with self._uow() as uow:
            sent = await uow.messages.find_sent(user_id, client_message_id)
        if sent is not None:
            raise MessageAlreadySentError(str(sent[0].id), None if sent[1] is None else str(sent[1]))

    async def _release(self, user_id: UUID, run_id: UUID) -> None:
        try:
            await self._control.release(user_id, run_id)
        except GenerationControlUnavailableError:
            logger.warning("generation slot not released; it expires on its own")


# --- the stream -------------------------------------------------------------------------------------------


class _FailureError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code, self.message, self.retryable = code, message, retryable


class _StopRequestedError(Exception):
    pass


_TIMEOUT_MESSAGE: Final = "The answer took too long and was stopped."
_RETRIEVAL_MESSAGE: Final = "The knowledge base could not be searched."
_PROVIDER_MESSAGE: Final = "The AI provider request failed."
_FILTERED_MESSAGE: Final = "The provider declined to generate a response."
_INTERNAL_MESSAGE: Final = "The answer could not be completed."
_OUTPUT_LIMIT_MESSAGE: Final = (
    "The model used the whole answer limit before writing an answer. "
    "Raise the assistant's answer token limit."
)


@dataclass(slots=True)
class _Progress:
    """What has been streamed so far; saved whatever way the stream ends."""

    registry: CitationRegistry = field(default_factory=lambda: CitationRegistry(()))
    checker: CitationFilter | None = None
    parts: list[str] = field(default_factory=list)
    saved: bool = False
    usage: UsageMeter = field(default_factory=UsageMeter)
    provider_called: bool = False  # a chat_answer usage event is due (ADR-031 §2)

    def text(self) -> str:
        return "".join(self.parts)

    def citations(self) -> list[MessageCitation]:
        if self.checker is None:
            return []
        return [_citation(self.registry, key, ordinal) for ordinal, key in enumerate(self.checker.cited, 1)]


def _citation(registry: CitationRegistry, key: str, ordinal: int) -> MessageCitation:
    cited = registry.citation(key)
    return MessageCitation(
        citation_key=key,
        ordinal=ordinal,
        document_id=cited.document_id,
        document_version_id=cited.document_version_id,
        chunk_id=cited.chunk_id,
        filename=cited.filename,
        page=cited.page,
        section=cited.section,
        sheet=cited.sheet,
        row=cited.row,
        snippet=cited.snippet,
        viewer_route=viewer_route(cited.document_id, cited.document_version_id, cited.chunk_id),
        links=cited.links,
    )


def _elapsed_ms(since: float) -> int:
    return round((time.monotonic() - since) * 1000)


class Generation:
    """One prepared answer. :meth:`events` may be consumed once."""

    def __init__(self, plan: _Plan, owner: SendMessage) -> None:
        self._plan = plan
        self._owner = owner
        self.run_id = plan.run.id
        self.conversation_id = plan.conversation_id

    async def events(self) -> AsyncIterator[ChatEvent]:
        plan, run = self._plan, self._plan.run
        started = time.monotonic()
        deadline = started + self._owner.timeout_seconds
        progress = _Progress()
        cancel = CancellationToken()
        stream: _ProviderStream | None = None
        naming: asyncio.Task[str | None] | None = None
        try:
            yield MessageStarted(
                plan.conversation_id,
                plan.user_message_id,
                plan.assistant_message_id,
                run.id,
                plan.created_at,
            )
            await self._retrieve(progress, deadline)
            run.retrieval_ms = _elapsed_ms(started)
            request = build_chat_request(
                model_id=plan.model_id,
                question=plan.question,
                registry=progress.registry,
                history=plan.history,
                assistant_instructions=plan.instructions,
                max_output_tokens=plan.max_output_tokens,
            )
            llm = self._owner._gateway.llm(plan.connection)
            progress.provider_called = True
            stream = _ProviderStream(
                llm.stream_chat(
                    request, cancel=cancel, timeout=plan.connection.timeout_seconds, usage=progress.usage
                ),
                deadline=deadline,
                stop_requested=self._stop_requested,
            )
            checker = progress.checker or CitationFilter(progress.registry)
            finished: Finished | None = None
            while finished is None:
                event = await stream.next()
                if isinstance(event, Finished):
                    finished = event
                    if not event.usage.tokens_unknown:  # the final counters win over partial ones
                        progress.usage.replace(event.usage)
                    continue
                piece = checker.feed(event.text)
                if piece.text:
                    if run.time_to_first_token_ms is None:
                        run.time_to_first_token_ms = _elapsed_ms(started)
                    progress.parts.append(piece.text)
                    yield TokenDelta(piece.text)
                for key in piece.new_citations:
                    yield CitationIssued(_citation(progress.registry, key, checker.cited.index(key) + 1))
            await stream.close()
            tail = checker.finish().text
            if tail:
                progress.parts.append(tail)
                yield TokenDelta(tail)
            run.prompt_tokens = finished.usage.input_tokens
            run.completion_tokens = finished.usage.output_tokens
            if finished.reason is FinishReason.CONTENT_FILTER:
                raise _FailureError("provider_content_filtered", _FILTERED_MESSAGE)
            if finished.reason is FinishReason.LENGTH and not progress.text().strip():
                # A reasoning model spent the whole output limit thinking: no answer is not a success.
                raise _FailureError(OUTPUT_LIMIT_REACHED, _OUTPUT_LIMIT_MESSAGE)
            reason = (
                RunFinishReason.LENGTH if finished.reason is FinishReason.LENGTH else RunFinishReason.STOP
            )
            await self._save(progress, started, RunStatus.COMPLETED, reason, None)
            # Started before the last event: a client that leaves now still gets its title (ADR-037 §1).
            naming = self._start_naming(progress)
            yield self._completed(progress, reason)
        except _StopRequestedError:
            cancel.cancel()
            if stream is not None:
                stream.abandon()
            tail = progress.checker.finish().text if progress.checker else ""
            if tail:
                progress.parts.append(tail)
                yield TokenDelta(tail)
            await self._save(progress, started, RunStatus.STOPPED, RunFinishReason.USER_CANCELLED, None)
            yield self._completed(progress, RunFinishReason.USER_CANCELLED)
        except Exception as exc:  # _FailureError, ProviderError, or a defect: the stream ends with an event
            cancel.cancel()
            if stream is not None:
                stream.abandon()
            failure = _as_failure(exc)
            if progress.checker is not None:
                progress.parts.append(progress.checker.finish().text)
            await self._save(progress, started, RunStatus.FAILED, RunFinishReason.ERROR, failure.code)
            yield GenerationFailed(failure.code, failure.message, failure.retryable)
        finally:
            cancel.cancel()
            if stream is not None:
                stream.abandon()
            if not progress.saved:
                # Cancelled: the process is stopping (a client leaving no longer cancels, ADR-039). Keep what
                # was written as an interrupted answer.
                task = asyncio.ensure_future(
                    self._save(
                        progress,
                        started,
                        RunStatus.FAILED,
                        RunFinishReason.ERROR,
                        INTERRUPTED,
                    )
                )
                _BACKGROUND.add(task)
                task.add_done_callback(_BACKGROUND.discard)
                await asyncio.shield(task)
        if naming is not None:
            title = await asyncio.shield(naming)
            if title is not None:
                yield ConversationTitled(plan.conversation_id, title)

    def _start_naming(self, progress: _Progress) -> asyncio.Task[str | None] | None:
        plan = self._plan
        answer = progress.text()
        if not plan.wants_title or not answer.strip():
            return None
        job = TitleJob(
            user_id=plan.user_id,
            conversation_id=plan.conversation_id,
            assistant_id=plan.run.assistant_id,
            model_config_id=plan.run.model_config_id,
            generation_run_id=plan.run.id,
            provider_id=plan.provider_id,
            connection=plan.connection,
            model_id=plan.model_id,
            question=plan.question,
            answer=answer,
            max_output_tokens=plan.max_output_tokens,
        )
        task = asyncio.ensure_future(self._owner.titler.run(self._owner._gateway, job))
        _NAMING.add(task)
        task.add_done_callback(_NAMING.discard)
        return task

    async def _retrieve(self, progress: _Progress, deadline: float) -> None:
        plan = self._plan
        if plan.scope is not None:
            query = normalize_query(plan.question[:MAX_QUERY_LENGTH])
            try:
                async with asyncio.timeout(max(0.0, deadline - time.monotonic())):
                    result = await self._owner._retrieve.search(
                        plan.scope,
                        query,
                        plan.settings,
                        SearchMode.HYBRID,
                        usage=UsageAttribution(
                            user_id=plan.user_id,
                            assistant_id=plan.run.assistant_id,
                            conversation_id=plan.conversation_id,
                        ),
                    )
            except TimeoutError:
                raise _FailureError("provider_timeout", _TIMEOUT_MESSAGE, retryable=True) from None
            except UpstreamProviderError as exc:
                raise _FailureError(
                    exc.code, _RETRIEVAL_MESSAGE, retryable=exc.code == "provider_timeout"
                ) from None
            except ApplicationError as exc:  # the embedding profile or its provider became unavailable
                raise _FailureError(exc.code, _RETRIEVAL_MESSAGE) from None
            progress.registry = CitationRegistry(result.chunks)
        plan.run.retrieved_chunk_ids = tuple(
            progress.registry.hit(key).chunk_id for key in progress.registry.ids
        )
        progress.checker = CitationFilter(progress.registry)

    async def _stop_requested(self) -> bool:
        try:
            return await self._owner._control.stop_requested(self.run_id)
        except GenerationControlUnavailableError:
            logger.warning("stop flag unavailable; the generation goes on")
            return False

    def _completed(self, progress: _Progress, reason: RunFinishReason) -> MessageCompleted:
        run = self._plan.run
        cited = tuple(progress.checker.cited) if progress.checker else ()
        return MessageCompleted(
            self._plan.assistant_message_id, reason, cited, run.prompt_tokens, run.completion_tokens
        )

    async def _record_usage(
        self, progress: _Progress, status: RunStatus, error_code: str | None
    ) -> UUID | None:
        """The provider call of this answer, with what the provider reported so far (ADR-031 §2)."""
        plan = self._plan
        return await record_usage(
            self._owner._usage,
            UsageEvent(
                operation=UsageOperation.CHAT_ANSWER,
                status=_USAGE_STATUS.get(status, UsageStatus.FAILED),
                provider_id=plan.provider_id,
                provider_type=plan.connection.provider_type,
                model_id=plan.model_id,
                usage=progress.usage.report,
                attribution=UsageAttribution(
                    user_id=plan.user_id,
                    assistant_id=plan.run.assistant_id,
                    conversation_id=plan.conversation_id,
                    model_config_id=plan.run.model_config_id,
                ),
                error_code=error_code if status is RunStatus.FAILED else None,
                idempotency_key=f"chat_answer:{plan.run.id}",
            ),
        )

    async def _save(
        self,
        progress: _Progress,
        started: float,
        status: RunStatus,
        reason: RunFinishReason,
        error_code: str | None,
    ) -> None:
        if progress.saved:
            return
        progress.saved = True
        plan, run = self._plan, self._plan.run
        now = self._owner._clock.now()
        run.status, run.finish_reason, run.error_code = status, reason, error_code
        run.rejected_citation_count = progress.checker.rejected if progress.checker else 0
        run.total_ms, run.finished_at = _elapsed_ms(started), now
        if progress.provider_called:
            run.usage_event_id = await self._record_usage(progress, status, error_code)
        message_status = {
            RunStatus.COMPLETED: MessageStatus.COMPLETED,
            RunStatus.STOPPED: MessageStatus.STOPPED,
        }.get(status, MessageStatus.FAILED)
        try:
            async with self._owner._uow() as uow:
                await uow.messages.finish(
                    plan.assistant_message_id,
                    content=progress.text(),
                    status=message_status,
                    error_code=error_code if message_status is MessageStatus.FAILED else None,
                    at=now,
                    citations=progress.citations(),
                )
                await uow.generation_runs.finish(run)
                await uow.commit()
        finally:
            await self._owner._release(plan.user_id, run.id)
        logger.info(
            "generation finished",
            extra={
                "generation_run_id": str(run.id),
                "status": status.value,
                "finish_reason": reason.value,
                "error_code": error_code,
                "chunks": len(run.retrieved_chunk_ids),
                "citations": len(progress.checker.cited) if progress.checker else 0,
                "rejected_citations": run.rejected_citation_count,
                "duration_ms": run.total_ms,
            },
        )


_USAGE_STATUS: Final = {
    RunStatus.COMPLETED: UsageStatus.SUCCEEDED,
    RunStatus.STOPPED: UsageStatus.CANCELLED,
}


def _as_failure(exc: BaseException) -> _FailureError:
    if isinstance(exc, _FailureError):
        return exc
    if isinstance(exc, ProviderError):
        logger.warning("generation failed", extra={"provider_error": exc.code.value})
        return _FailureError(exc.code.value, _PROVIDER_MESSAGE, retryable=exc.retryable)
    logger.error("generation failed", extra={"error_type": type(exc).__name__})
    return _FailureError(INTERNAL_ERROR, _INTERNAL_MESSAGE)


class _ProviderStream:
    """Reads the provider's events while watching the hard deadline and the stop flag: the flag is checked
    between events and at least every :data:`STOP_POLL_SECONDS` while waiting for one."""

    def __init__(
        self,
        events: AsyncIterator[ChatStreamEvent],
        *,
        deadline: float,
        stop_requested: Callable[[], Awaitable[bool]],
    ) -> None:
        self._events = events
        self._deadline = deadline
        self._stop_requested = stop_requested
        self._pending: asyncio.Future[ChatStreamEvent] | None = None
        self._checked = time.monotonic()

    async def next(self) -> ChatStreamEvent:
        if time.monotonic() - self._checked >= STOP_POLL_SECONDS:
            await self._check_stop()
        pending = asyncio.ensure_future(anext(self._events))
        self._pending = pending
        while not pending.done():
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise _FailureError("provider_timeout", _TIMEOUT_MESSAGE, retryable=True)
            await asyncio.wait({pending}, timeout=min(STOP_POLL_SECONDS, remaining))
            if not pending.done():
                await self._check_stop()
        self._pending = None
        try:
            return pending.result()
        except StopAsyncIteration:
            raise _FailureError("provider_invalid_response", _PROVIDER_MESSAGE) from None

    async def _check_stop(self) -> None:
        self._checked = time.monotonic()
        if await self._stop_requested():
            raise _StopRequestedError

    async def close(self) -> None:
        closer = getattr(self._events, "aclose", None)
        if closer is not None:
            with suppress(Exception):
                await closer()

    def abandon(self) -> None:
        """Stop reading without waiting: a read in flight is cancelled (the adapter closes its connection)."""
        if self._pending is not None and not self._pending.done():
            self._pending.cancel()
        self._pending = None

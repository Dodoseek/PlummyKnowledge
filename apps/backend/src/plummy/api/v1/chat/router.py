"""``POST /api/v1/chat/stream``, ``GET /api/v1/chat/runs/{id}/stream`` and
``POST /api/v1/chat/runs/{id}/stop`` (API_CONTRACTS.md §3, ADR-019, ADR-039).

Everything that can be refused is refused before the response starts, as ordinary problem details. The answer
is then written in the background (ADR-039): the response only follows the generation's events, so a client
that leaves stops reading, not the answer, and can follow it again later. A heartbeat keeps proxies from
closing a quiet connection.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response, status
from fastapi.responses import StreamingResponse

from plummy.api.dependencies import ResourcesDep
from plummy.api.security import CurrentContext
from plummy.api.v1.chat.schemas import ChatStreamRequest, event_payload, frame, heartbeat_frame
from plummy.application.chat.background import START
from plummy.application.chat.send import SendCommand
from plummy.application.ports import LoggedChatEvent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

HEARTBEAT_SECONDS: Final = 15.0
STREAM_HEADERS: Final = {
    "Cache-Control": "no-cache, no-store",
    "X-Accel-Buffering": "no",  # an nginx in front must not buffer the stream (ADR-019)
}
_EVENT_ID: Final = re.compile(r"^\d{1,20}-\d{1,20}$")


async def _frames(events: AsyncIterator[LoggedChatEvent | None]) -> AsyncIterator[bytes]:
    quiet_since = time.monotonic()
    try:
        async for event in events:
            if event is not None:
                quiet_since = time.monotonic()
                yield frame(event.name, event.data, event_id=event.id or None)
            elif time.monotonic() - quiet_since >= HEARTBEAT_SECONDS:
                quiet_since = time.monotonic()
                yield heartbeat_frame(datetime.now(UTC))
    except Exception as exc:  # e.g. Redis failed while reading: the stream just ends, the answer goes on
        logger.error("chat stream failed", extra={"error_type": type(exc).__name__})


def _stream(events: AsyncIterator[LoggedChatEvent | None]) -> StreamingResponse:
    return StreamingResponse(_frames(events), media_type="text/event-stream", headers=STREAM_HEADERS)


@router.post("/stream", response_class=StreamingResponse)
async def chat_stream(
    body: ChatStreamRequest, request: Request, context: CurrentContext, resources: ResourcesDep
) -> StreamingResponse:
    generation = await resources.chat.send.prepare(
        context,
        SendCommand(
            conversation_id=body.conversation_id,
            assistant_id=body.assistant_id,
            content=body.content,
            client_message_id=body.client_message_id,
            model_config_id=body.model_config_id,
        ),
    )
    correlation_id = getattr(request.state, "request_id", None)
    serialize = partial(
        event_payload, correlation_id=correlation_id if isinstance(correlation_id, str) else None
    )
    resources.chat.background.start(generation, serialize)
    return _stream(resources.chat.follow.events(generation.run_id))


@router.get("/runs/{run_id}/stream", response_class=StreamingResponse)
async def follow_generation(
    run_id: UUID,
    context: CurrentContext,
    resources: ResourcesDep,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """The events of a generation again, from the start or after ``Last-Event-ID`` (ADR-039 §2)."""
    await resources.chat.follow.open(context, run_id)
    after = last_event_id if last_event_id is not None and _EVENT_ID.match(last_event_id) else START
    return _stream(resources.chat.follow.events(run_id, after=after))


@router.post("/runs/{run_id}/stop", status_code=status.HTTP_202_ACCEPTED)
async def stop_generation(run_id: UUID, context: CurrentContext, resources: ResourcesDep) -> Response:
    await resources.chat.stop.execute(context, run_id)
    return Response(status_code=status.HTTP_202_ACCEPTED, headers={"Cache-Control": "no-store"})

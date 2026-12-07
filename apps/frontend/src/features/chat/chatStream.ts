import { CSRF_HEADER } from '../../shared/api/baseApi';
import { fromHttpStatus, type ApiError } from '../../shared/api/errors';
import { config } from '../../shared/config/env';
import type { Citation } from './chatApi';
import { readSse } from './sse';

/** `POST /chat/stream` body (API_CONTRACTS.md §3.1). Knowledge base IDs are never sent (ADR-005). */
export interface SendBody {
  conversation_id: string | null;
  assistant_id: string | null;
  content: string;
  client_message_id: string;
  /** One of the assistant's `models` (ADR-038); omitted: the conversation's or the main model. */
  model_config_id?: string;
}

export interface MessageStart {
  conversation_id: string;
  user_message_id: string;
  assistant_message_id: string;
  generation_run_id: string;
  created_at: string;
}

export interface MessageComplete {
  assistant_message_id: string;
  finish_reason: 'stop' | 'length' | 'user_cancelled';
  citation_ids: string[];
  usage: { prompt_tokens: number | null; completion_tokens: number | null };
}

export interface StreamFailure {
  code: string;
  message: string;
  retryable: boolean;
  correlation_id: string | null;
}

/** The conversation got a generated title after its first answer (ADR-037). */
export interface ConversationTitle {
  conversation_id: string;
  title: string;
}

/** `id`: the event's position in the generation's log, to resume after it (`Last-Event-ID`, ADR-039). */
export type ChatEvent = (
  | { type: 'message_start'; data: MessageStart }
  | { type: 'token'; data: { delta: string } }
  | { type: 'citation'; data: Citation }
  | { type: 'message_complete'; data: MessageComplete }
  | { type: 'error'; data: StreamFailure }
  | { type: 'conversation_title'; data: ConversationTitle }
) & { id: string };

const KNOWN = new Set([
  'message_start',
  'token',
  'citation',
  'message_complete',
  'error',
  'conversation_title',
]);

/** Refused before the stream started: an ordinary problem+json response (API_CONTRACTS.md §3.1). */
export class ChatRequestError extends Error {
  override name = 'ChatRequestError';
  constructor(
    readonly error: ApiError,
    readonly body: Record<string, unknown>,
  ) {
    super(error.message);
  }
}

async function problemOf(response: Response): Promise<ChatRequestError> {
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    data = undefined;
  }
  const body = typeof data === 'object' && data !== null ? (data as Record<string, unknown>) : {};
  return new ChatRequestError(fromHttpStatus(response.status, data), body);
}

async function* eventsOf(response: Response): AsyncGenerator<ChatEvent> {
  if (!response.ok) throw await problemOf(response);
  if (response.body === null || !response.headers.get('Content-Type')?.startsWith('text/event-stream')) {
    throw new ChatRequestError(
      {
        kind: 'parse',
        message: 'The server sent an unexpected response.',
        messageKey: 'error.unexpectedResponse',
      },
      {},
    );
  }
  for await (const event of readSse(response.body)) {
    if (!KNOWN.has(event.event)) continue;
    let data: unknown;
    try {
      data = JSON.parse(event.data);
    } catch {
      continue;
    }
    if (typeof data !== 'object' || data === null) continue;
    yield { type: event.event, data, id: event.id } as ChatEvent;
  }
}

/**
 * Sends a message and yields the answer's events. Throws {@link ChatRequestError} when refused before the
 * stream, a `TypeError` when the network fails, an `AbortError` when `signal` aborts. Aborting only stops
 * reading: the answer is still written and saved (ADR-039), and {@link followRun} reads it again. Heartbeats
 * and unknown events are skipped.
 */
export async function* streamChat(
  body: SendBody,
  csrfToken: string | null,
  signal: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const headers: Record<string, string> = {
    Accept: 'text/event-stream, application/problem+json',
    'Content-Type': 'application/json',
  };
  if (csrfToken !== null) headers[CSRF_HEADER] = csrfToken;
  const response = await fetch(`${config.apiBaseUrl}/chat/stream`, {
    method: 'POST',
    credentials: 'include',
    headers,
    body: JSON.stringify(body),
    signal,
  });
  yield* eventsOf(response);
}

/**
 * Follows an answer being written (`GET /chat/runs/{id}/stream`, ADR-039): all its events, or those after
 * `lastEventId`. Throws {@link ChatRequestError} with `generation_finished` (409) when the answer is done and
 * its events are gone (the messages hold it) and `not_found` (404) for a run that is not the user's.
 */
export async function* followRun(
  runId: string,
  lastEventId: string | null,
  signal: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const headers: Record<string, string> = { Accept: 'text/event-stream, application/problem+json' };
  if (lastEventId !== null && lastEventId !== '') headers['Last-Event-ID'] = lastEventId;
  const response = await fetch(`${config.apiBaseUrl}/chat/runs/${encodeURIComponent(runId)}/stream`, {
    credentials: 'include',
    headers,
    signal,
  });
  yield* eventsOf(response);
}

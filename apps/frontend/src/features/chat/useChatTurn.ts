import { useCallback, useEffect, useRef, useState } from 'react';

import { useAppDispatch, useAppSelector } from '../../app/store/hooks';
import { CONVERSATIONS_TAG, MESSAGES_TAG, USAGE_LIMITS_TAG, baseApi } from '../../shared/api/baseApi';
import { CHAT_LIMITS } from '../usage/usageApi';
import { useI18n, type Lookup } from '../../i18n/context';
import { messageFor } from '../../shared/api/messages';
import { selectCsrfToken } from '../../shared/auth/csrfSlice';
import { useStopGenerationMutation, type Citation } from './chatApi';
import {
  ChatRequestError,
  followRun,
  streamChat,
  type ChatEvent,
  type MessageComplete,
  type MessageStart,
} from './chatStream';

export type TurnStatus = 'sending' | 'streaming' | 'completed' | 'stopped' | 'failed';

/** The question being answered right now; replaced by the saved messages once they are reloaded. */
export interface Turn {
  clientMessageId: string;
  question: string;
  start: MessageStart | null;
  answer: string;
  citations: Citation[];
  status: TurnStatus;
  /** Shown under the answer (or instead of it, when refused before the stream). */
  error: { message: string; correlationId?: string; code?: string } | null;
  stopping: boolean;
  /** How a finished answer ended; `length`: cut at the assistant's answer token limit. */
  finishReason: MessageComplete['finish_reason'] | null;
}

interface SendArgs {
  conversationId: string | null;
  assistantId: string | null;
  question: string;
  /** Chosen under the message box (ADR-038); undefined keeps the conversation's model. */
  modelConfigId?: string;
  /** Called once the backend saved the question, with the (possibly new) conversation. */
  onStarted?: (start: MessageStart) => void;
}

/** An answer still being written when the chat was opened (ADR-039): followed by its generation. */
export interface ResumeArgs {
  question: string;
  start: MessageStart;
}

/** How often a stream that ended without its last event is followed again (ADR-039). */
const RECONNECTS = 2;

/** Codes for which the saved messages tell the rest: the answer is done, or the conversation is busy. */
const READ_THE_MESSAGES = new Set(['generation_finished', 'generation_in_progress', 'not_found']);

/** Codes of a failure inside the stream with a message of their own (`chat.stream.<code>`). */
function streamMessage(code: string, lookup: Lookup): string | undefined {
  return lookup(`chat.stream.${code}`);
}

function newId(): string {
  return crypto.randomUUID();
}

/**
 * Sends one message and follows its answer stream (API_CONTRACTS.md §3), or follows an answer still being
 * written ({@link resume}). Leaving the page or clearing only stops reading: the server writes the answer to
 * the end (ADR-039), and coming back follows it again. A stream that ends early is followed again from its
 * last event.
 */
export function useChatTurn() {
  const { lookup } = useI18n();
  const dispatch = useAppDispatch();
  const csrfToken = useAppSelector(selectCsrfToken);
  const [stopGeneration] = useStopGenerationMutation();
  const [turn, setTurn] = useState<Turn | null>(null);
  const controller = useRef<AbortController | null>(null);

  useEffect(
    () => () => {
      controller.current?.abort();
    },
    [],
  );

  const refresh = useCallback(
    (conversationId: string | null) => {
      // The limit indicator (ADR-038) changes with every answer.
      const tags = [
        { type: CONVERSATIONS_TAG, id: 'LIST' } as const,
        { type: USAGE_LIMITS_TAG, id: CHAT_LIMITS } as const,
      ];
      dispatch(
        baseApi.util.invalidateTags(
          conversationId === null
            ? tags
            : [
                ...tags,
                { type: CONVERSATIONS_TAG, id: conversationId },
                { type: MESSAGES_TAG, id: conversationId },
              ],
        ),
      );
    },
    [dispatch],
  );

  /**
   * Follows one turn: `open` gives its events (the first time with `lastEventId` null). Returns the
   * conversation it belongs to, once known.
   */
  const run = useCallback(
    async (
      initial: Turn,
      conversationId: string | null,
      open: (lastEventId: string | null, signal: AbortSignal) => AsyncGenerator<ChatEvent>,
      onStarted?: (start: MessageStart) => void,
    ) => {
      controller.current?.abort();
      const abort = new AbortController();
      controller.current = abort;
      setTurn(initial);
      // Only this turn's events change the state: a turn replaced by another one is left alone.
      const update = (change: (current: Turn) => Turn) => {
        if (abort.signal.aborted) return;
        setTurn((current) =>
          current?.clientMessageId === initial.clientMessageId ? change(current) : current,
        );
      };
      const lost = () => {
        update((current) =>
          current.status === 'streaming' || current.status === 'sending'
            ? {
                ...current,
                status: 'failed',
                error: { message: streamMessage('client_disconnected', lookup) ?? '' },
              }
            : current,
        );
      };
      let saved = conversationId;
      let source = open;
      let runId = initial.start?.generation_run_id ?? null;
      let lastEventId: string | null = null;
      let ended = false;
      try {
        for (let attempt = 0; !ended && attempt <= RECONNECTS; attempt += 1) {
          // A stream that ended early is followed again after its last event, when the run is known.
          if (attempt > 0 && runId === null) break;
          for await (const event of source(attempt === 0 ? null : lastEventId, abort.signal)) {
            if (event.id !== '') lastEventId = event.id;
            switch (event.type) {
              case 'message_start':
                saved = event.data.conversation_id;
                runId = event.data.generation_run_id;
                update((current) => ({
                  ...current,
                  start: event.data,
                  status: current.status === 'sending' ? 'streaming' : current.status,
                }));
                if (attempt === 0) onStarted?.(event.data);
                break;
              case 'token':
                update((current) => ({ ...current, answer: current.answer + event.data.delta }));
                break;
              case 'citation':
                update((current) => ({ ...current, citations: [...current.citations, event.data] }));
                break;
              case 'message_complete':
                ended = true;
                update((current) => ({
                  ...current,
                  status: event.data.finish_reason === 'user_cancelled' ? 'stopped' : 'completed',
                  finishReason: event.data.finish_reason,
                }));
                break;
              case 'conversation_title':
                // Sent after message_complete: the list and the header show the new title now.
                refresh(event.data.conversation_id);
                break;
              case 'error':
                ended = true;
                update((current) => ({
                  ...current,
                  status: 'failed',
                  error: {
                    code: event.data.code,
                    message:
                      streamMessage(event.data.code, lookup) ??
                      messageFor({ kind: 'http', ...event.data }, lookup),
                    ...(event.data.correlation_id !== null && { correlationId: event.data.correlation_id }),
                  },
                }));
                break;
            }
          }
          const known = runId;
          if (known !== null) source = (after, signal) => followRun(known, after, signal);
        }
        if (!ended) lost();
      } catch (error) {
        if (abort.signal.aborted) {
          // The page went away or the chat was cleared: the answer goes on (ADR-039). A turn still kept (the
          // component stayed) gives way to the saved messages, which follow the answer again.
          if (controller.current === abort) {
            setTurn((current) => (current?.clientMessageId === initial.clientMessageId ? null : current));
          }
          return;
        }
        if (error instanceof ChatRequestError) {
          const code = error.error.code;
          if (code === 'message_already_sent' || (code !== undefined && READ_THE_MESSAGES.has(code))) {
            // The saved messages hold the answer (or the one still being written, followed from there).
            setTurn((current) => (current?.clientMessageId === initial.clientMessageId ? null : current));
          } else {
            update((current) => ({
              ...current,
              status: 'failed',
              error: {
                message: messageFor(error.error, lookup),
                ...(error.error.correlationId !== undefined && {
                  correlationId: error.error.correlationId,
                }),
              },
            }));
          }
        } else {
          lost();
        }
      } finally {
        if (controller.current === abort) controller.current = null;
        refresh(saved);
      }
    },
    [refresh, lookup],
  );

  const send = useCallback(
    async ({ conversationId, assistantId, question, modelConfigId, onStarted }: SendArgs) => {
      const clientMessageId = newId();
      const body = {
        conversation_id: conversationId,
        assistant_id: conversationId === null ? assistantId : null,
        content: question,
        client_message_id: clientMessageId,
        ...(modelConfigId !== undefined && { model_config_id: modelConfigId }),
      };
      await run(
        {
          clientMessageId,
          question,
          start: null,
          answer: '',
          citations: [],
          status: 'sending',
          error: null,
          stopping: false,
          finishReason: null,
        },
        conversationId,
        (_lastEventId, signal) => streamChat(body, csrfToken, signal),
        onStarted,
      );
    },
    [csrfToken, run],
  );

  /** Follows an answer being written from its first event (the text so far, then the rest live). */
  const resume = useCallback(
    async ({ question, start }: ResumeArgs) => {
      await run(
        {
          clientMessageId: newId(),
          question,
          start,
          answer: '',
          citations: [],
          status: 'streaming',
          error: null,
          stopping: false,
          finishReason: null,
        },
        start.conversation_id,
        (lastEventId, signal) => followRun(start.generation_run_id, lastEventId, signal),
      );
    },
    [run],
  );

  const stop = useCallback(async () => {
    const runId = turn?.start?.generation_run_id;
    if (runId === undefined) return;
    setTurn((current) => (current === null ? current : { ...current, stopping: true }));
    // The stream ends with message_complete (user_cancelled); a failed request just leaves it running.
    await stopGeneration(runId);
  }, [stopGeneration, turn?.start?.generation_run_id]);

  const clear = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setTurn(null);
  }, []);

  return {
    turn,
    send,
    resume,
    stop,
    clear,
    busy: turn?.status === 'sending' || turn?.status === 'streaming',
  };
}

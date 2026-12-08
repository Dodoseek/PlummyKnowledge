import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import {
  browserStorageDump,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
  SESSION,
  chooseOption,
} from '../../test/utils';
import { PHONE_WIDTH, setViewportWidth } from '../../test/viewport';
import type { Citation } from './chatApi';
import { CITATION } from './fixtures';

const ASSISTANT_ID = '0190a000-0000-7000-8000-000000000201';
const CONVERSATION_ID = '0190a000-0000-7000-8000-000000000301';
const START = {
  conversation_id: CONVERSATION_ID,
  user_message_id: '0190a000-0000-7000-8000-000000000401',
  assistant_message_id: '0190a000-0000-7000-8000-000000000402',
  generation_run_id: '0190a000-0000-7000-8000-000000000501',
  created_at: '2026-11-25T10:00:00Z',
};

const ASSISTANT = {
  id: ASSISTANT_ID,
  name: 'HR helper',
  description: null,
  availability: { available: true, reason: null },
};
const page = (items: unknown[]) => jsonResponse({ items, next_cursor: null, has_more: false });
const conversation = (available = true, title = 'Vacation rules') => ({
  id: CONVERSATION_ID,
  title,
  title_source: 'generated',
  assistant: { id: ASSISTANT_ID, name: 'HR helper', available },
  created_at: '2026-11-25T10:00:00Z',
  updated_at: '2026-11-25T10:00:00Z',
  last_message_at: '2026-11-25T10:00:00Z',
});
const message = (id: string, role: 'user' | 'assistant', content: string, extra: object = {}) => ({
  id,
  sequence: role === 'user' ? 1 : 2,
  role,
  content,
  status: 'completed',
  error_code: null,
  citations: [],
  created_at: '2026-11-25T10:00:00Z',
  completed_at: '2026-11-25T10:00:01Z',
  ...extra,
});

const frame = (event: string, data: unknown, id?: string) =>
  `${id === undefined ? '' : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const COMPLETE = {
  assistant_message_id: START.assistant_message_id,
  finish_reason: 'stop',
  citation_ids: ['c1'],
  usage: { prompt_tokens: 10, completion_tokens: 5 },
};

/** An SSE response; `push` adds frames later, `close` ends the stream. */
function sse(...frames: string[]) {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(created) {
      controller = created;
      for (const text of frames) created.enqueue(encoder.encode(text));
    },
  });
  return {
    response: new Response(body, { headers: { 'Content-Type': 'text/event-stream' } }),
    push: (text: string) => {
      controller.enqueue(encoder.encode(text));
    },
    close: () => {
      controller.close();
    },
  };
}

function finished(...frames: string[]) {
  const stream = sse(...frames);
  stream.close();
  return stream.response;
}

const ANSWER_FRAMES = [
  frame('message_start', START),
  frame('token', { delta: 'File the request ' }),
  frame('citation', CITATION),
  frame('token', { delta: 'two weeks ahead [c1].' }),
  frame('message_complete', COMPLETE),
];
const ANSWER = finished(...ANSWER_FRAMES);

function renderAt(
  path: string,
  handlers: Parameters<typeof mockApi>[0] = {},
  session: unknown = MEMBER_SESSION,
) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /conversations': page([]),
    'GET /assistants': page([ASSISTANT]),
    [`GET /conversations/${CONVERSATION_ID}`]: jsonResponse(conversation()),
    [`GET /conversations/${CONVERSATION_ID}/messages`]: page([]),
    ...handlers,
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { fetchMock, router };
}

function requests(fetchMock: ReturnType<typeof mockApi>, method: string, pathname: string): Request[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(pathname));
}

async function ask(question: string) {
  const user = userEvent.setup();
  const box = await screen.findByRole('textbox', { name: 'Message' });
  await waitFor(() => {
    expect(box).toBeEnabled();
  });
  await user.type(box, `${question}{Enter}`);
  return user;
}

/** jsdom has no ResizeObserver: a stand-in that reports a resize when the test says so. */
function stubResizeObserver() {
  const observed: { target: Element; observer: ResizeObserver; callback: ResizeObserverCallback }[] = [];
  class FakeResizeObserver implements ResizeObserver {
    constructor(private readonly callback: ResizeObserverCallback) {}
    observe(target: Element) {
      observed.push({ target, observer: this, callback: this.callback });
    }
    unobserve(target: Element) {
      observed.splice(0, observed.length, ...observed.filter((item) => item.target !== target));
    }
    disconnect() {
      observed.splice(0, observed.length, ...observed.filter((item) => item.observer !== this));
    }
  }
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  return (target: Element) => {
    for (const item of observed.filter((entry) => entry.target === target)) item.callback([], item.observer);
  };
}

/** jsdom has no layout: the message box measures what `measure` says. */
function stubComposerLayout(measure: { scrollHeight: () => number; clientWidth?: () => number }) {
  vi.spyOn(HTMLTextAreaElement.prototype, 'scrollHeight', 'get').mockImplementation(measure.scrollHeight);
  if (measure.clientWidth !== undefined) {
    vi.spyOn(HTMLTextAreaElement.prototype, 'clientWidth', 'get').mockImplementation(measure.clientWidth);
  }
}

const nextFrame = () =>
  new Promise<void>((resolve) => {
    requestAnimationFrame(() => {
      resolve();
    });
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('chat', () => {
  it('streams an answer with a citation and opens the cited source', async () => {
    const { fetchMock, router } = renderAt('/chat', {
      'POST /chat/stream': () => ANSWER,
      [`GET /documents/${CITATION.document_id}/versions/${CITATION.document_version_id}/chunks/${CITATION.chunk_id}/view`]:
        jsonResponse({
          document: { id: CITATION.document_id, filename: 'handbook.pdf', mime_type: 'application/pdf' },
          version: {
            id: CITATION.document_version_id,
            version_number: 1,
            is_current: true,
            original_viewable: false,
          },
          chunk: {
            id: CITATION.chunk_id,
            content: 'Vacation requests are filed two weeks ahead.',
            page_start: 4,
            page_end: 4,
            section_path: ['Vacation'],
            sheet_name: null,
            row_start: null,
            row_end: null,
          },
          context: { before: ['Leave policy.'], after: [] },
        }),
    });
    expect(await screen.findByRole('combobox')).toHaveAttribute('data-value', ASSISTANT_ID);
    // The author's link sits next to the disclaimer under the input.
    const author = screen.getByRole('link', { name: 'Made by PlummyCode' });
    expect(author).toHaveAttribute('href', 'https://plummycode.ru');
    expect(author).toHaveAttribute('rel', 'noopener noreferrer');
    const user = await ask('How early do I file a vacation?');

    const answer = await screen.findByTestId('answer');
    await waitFor(() => {
      expect(answer).toHaveTextContent('File the request two weeks ahead');
    });
    expect(screen.getByText('How early do I file a vacation?')).toBeInTheDocument();
    expect(screen.getByTestId('citation-card')).toHaveTextContent('handbook.pdf');
    // The new conversation gets its address without reloading the page.
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/chat/${CONVERSATION_ID}`);
    });

    const [sent] = requests(fetchMock, 'POST', '/chat/stream');
    expect(sent?.headers.get('X-CSRF-Token')).toBe(SESSION.csrf_token);
    expect(sent?.credentials).toBe('include');
    const body = (await sent?.json()) as Record<string, unknown>;
    expect(body).toEqual({
      conversation_id: null,
      assistant_id: ASSISTANT_ID,
      content: 'How early do I file a vacation?',
      client_message_id: expect.stringMatching(/^[0-9a-f-]{36}$/) as unknown,
    });
    // Knowledge bases are never chosen by the client (ADR-005).
    expect(JSON.stringify(body)).not.toMatch(/knowledge/);

    // The source opens in a panel next to the chat; the chat stays where it is.
    await user.click(screen.getByRole('link', { name: 'Source 1: handbook.pdf' }));
    const panel = await screen.findByTestId('source-panel');
    expect(await within(panel).findByTestId('cited-passage')).toHaveTextContent(
      'Vacation requests are filed',
    );
    expect(within(panel).getByText('Leave policy.')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/chat/${CONVERSATION_ID}`);
    expect(within(panel).getByRole('link', { name: 'Open on a separate page' })).toHaveAttribute(
      'href',
      `/viewer/documents/${CITATION.document_id}/versions/${CITATION.document_version_id}?chunk=${CITATION.chunk_id}`,
    );
    // Neither the session nor the conversation ends up in browser storage (only the color mode is there).
    const stored = browserStorageDump();
    for (const value of [SESSION.csrf_token, CONVERSATION_ID, 'vacation', 'two weeks']) {
      expect(stored.toLowerCase()).not.toContain(value.toLowerCase());
    }
  });

  it('shows the generated title sent after the answer (ADR-037)', async () => {
    const stream = sse(...ANSWER_FRAMES);
    let titled = false;
    const { fetchMock } = renderAt('/chat', {
      'POST /chat/stream': () => stream.response,
      'GET /conversations': () =>
        titled ? page([conversation(true, 'Filing vacation requests')]) : page([]),
    });
    await ask('How early do I file a vacation?');
    await waitFor(() => {
      expect(screen.getByTestId('answer')).toHaveTextContent('File the request two weeks ahead');
    });
    // The answer is complete while the stream still waits for the title: the box is usable again.
    const listed = requests(fetchMock, 'GET', '/conversations').length;
    titled = true;
    stream.push(
      frame('conversation_title', {
        conversation_id: CONVERSATION_ID,
        title: 'Filing vacation requests',
      }),
    );
    // The list is fetched again at once, before the stream ends.
    expect(await screen.findByText('Filing vacation requests')).toBeInTheDocument();
    expect(requests(fetchMock, 'GET', '/conversations').length).toBeGreaterThan(listed);
    stream.close();
  });

  it('stops a running answer and keeps the partial text', async () => {
    const stream = sse(frame('message_start', START), frame('token', { delta: 'Partial' }));
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => stream.response,
      [`POST /chat/runs/${START.generation_run_id}/stop`]: () => new Response(null, { status: 202 }),
    });
    const user = await ask('Long question');
    await waitFor(() => {
      expect(screen.getByTestId('answer')).toHaveTextContent('Partial');
    });
    // While the answer is written, the send button turns into Stop.
    expect(screen.queryByRole('button', { name: 'Send' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', `/chat/runs/${START.generation_run_id}/stop`)).toHaveLength(1);
    });
    stream.push(
      frame('message_complete', { ...COMPLETE, finish_reason: 'user_cancelled', citation_ids: [] }),
    );
    stream.close();
    expect(await screen.findByText('Stopped')).toBeInTheDocument();
    expect(screen.getByTestId('answer')).toHaveTextContent('Partial');
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    // The existing conversation is continued, not a new one started.
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body.conversation_id).toBe(CONVERSATION_ID);
    expect(body.assistant_id).toBeNull();
  });

  it('keeps the partial answer and shows the request ID when the stream fails', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () =>
        finished(
          frame('message_start', START),
          frame('token', { delta: 'Half an answer' }),
          frame('error', {
            code: 'provider_error',
            message: 'The AI provider request failed.',
            retryable: true,
            correlation_id: 'req-42',
          }),
        ),
    });
    await ask('Question');
    const error = await screen.findByTestId('turn-error');
    expect(error).toHaveTextContent('The AI provider request failed. Try again later.');
    expect(error).toHaveTextContent('req-42');
    expect(screen.getByTestId('answer')).toHaveTextContent('Half an answer');
    // The composer is usable again.
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  });

  it('explains an answer limit spent on reasoning and links managers to the assistant', async () => {
    renderAt(
      `/chat/${CONVERSATION_ID}`,
      {
        'POST /chat/stream': () =>
          finished(
            frame('message_start', START),
            frame('error', {
              code: 'output_limit_reached',
              message: 'The model used the whole answer limit before writing an answer.',
              retryable: false,
              correlation_id: 'req-7',
            }),
          ),
      },
      { ...MEMBER_SESSION, permissions: ['chat.use', 'assistants.manage'] },
    );
    await ask('Question');
    const error = await screen.findByTestId('turn-error');
    expect(error).toHaveTextContent('spent the whole answer limit on reasoning');
    expect(within(error).getByRole('link', { name: "Open the assistant's settings" })).toHaveAttribute(
      'href',
      `/admin/assistants/${ASSISTANT_ID}`,
    );
  });

  it('tells a member without assistants.manage to ask the administrator', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m2', 'assistant', '', { status: 'failed', error_code: 'output_limit_reached' }),
        message('m1', 'user', 'Question'),
      ]),
    });
    const error = await screen.findByTestId('message-error');
    expect(error).toHaveTextContent('spent the whole answer limit on reasoning');
    expect(error).toHaveTextContent('Ask your administrator');
    expect(within(error).queryByRole('link')).toBeNull();
    expect(screen.getByText('Failed')).toBeInTheDocument();
  });

  it('marks an answer cut at the answer token limit, live and in the history', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () =>
        finished(
          frame('message_start', START),
          frame('token', { delta: 'The first half' }),
          frame('message_complete', { ...COMPLETE, citation_ids: [], finish_reason: 'length' }),
        ),
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m2', 'assistant', 'An older cut answer', { finish_reason: 'length' }),
        message('m1', 'user', 'Older question'),
      ]),
    });
    expect(await screen.findByText('Cut off: answer token limit reached')).toBeInTheDocument();
    await ask('Question');
    await waitFor(() => {
      expect(screen.getAllByText('Cut off: answer token limit reached')).toHaveLength(2);
    });
    expect(screen.queryByTestId('turn-error')).toBeNull();
  });

  it('sends the same question again with Retry', async () => {
    let attempts = 0;
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => {
        attempts += 1;
        return attempts === 1 ? problem(503, 'provider_unavailable') : ANSWER;
      },
    });
    const user = await ask('Will it work?');
    const error = await screen.findByTestId('turn-error');
    await user.click(within(error).getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(screen.getByTestId('answer')).toHaveTextContent('two weeks ahead');
    });
    expect(screen.queryByTestId('turn-error')).toBeNull();
    const sent = requests(fetchMock, 'POST', '/chat/stream');
    expect(sent).toHaveLength(2);
    const bodies = (await Promise.all(sent.map((request) => request.json()))) as Record<string, unknown>[];
    expect(bodies.map((body) => body.content)).toEqual(['Will it work?', 'Will it work?']);
    // A new attempt is a new message for the backend.
    expect(bodies[0]?.client_message_id).not.toBe(bodies[1]?.client_message_id);
  });

  it('copies a finished answer without the citation markers', async () => {
    // user-event provides the clipboard (jsdom has none, and then the button is not offered).
    const user = userEvent.setup();
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m2', 'assistant', 'File it two weeks ahead [c1].', { citations: [CITATION] }),
        message('m1', 'user', 'When?'),
      ]),
    });
    await user.click(await screen.findByRole('button', { name: 'Copy' }));
    expect(await navigator.clipboard.readText()).toBe('File it two weeks ahead.');
    expect(await screen.findByText('Copied')).toBeInTheDocument();
  });

  it('offers no copy while the answer is written', async () => {
    const stream = sse(frame('message_start', START), frame('token', { delta: 'Partial' }));
    renderAt(`/chat/${CONVERSATION_ID}`, { 'POST /chat/stream': () => stream.response });
    await ask('Question');
    await waitFor(() => {
      expect(screen.getByTestId('answer')).toHaveTextContent('Partial');
    });
    expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull();
    stream.close();
  });

  it('greets in a new chat with the assistant and its description', async () => {
    renderAt('/chat', {
      'GET /assistants': page([
        { ...ASSISTANT, description: 'Vacations, policies, benefits' },
        { ...ASSISTANT, id: 'other', name: 'IT help', description: null },
      ]),
    });
    expect(await screen.findByRole('heading', { name: 'How can I help you today?' })).toBeInTheDocument();
    expect(screen.getByTestId('assistant-description')).toHaveTextContent('Vacations, policies, benefits');
    const user = userEvent.setup();
    await chooseOption(user, screen.getByRole('combobox', { name: 'Assistant' }), 'other');
    expect(screen.queryByTestId('assistant-description')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
  });

  it('opens a cited source in a full-screen panel on a phone', async () => {
    setViewportWidth(PHONE_WIDTH);
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m2', 'assistant', 'Two weeks [c1].', { citations: [CITATION] }),
        message('m1', 'user', 'When?'),
      ]),
      [`GET /documents/${CITATION.document_id}/versions/${CITATION.document_version_id}/chunks/${CITATION.chunk_id}/view`]:
        problem(404, 'not_found'),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('link', { name: 'handbook.pdf' }));
    const panel = await screen.findByTestId('source-panel');
    // Access was revoked since the answer: the panel says so instead of showing the text.
    expect(await within(panel).findByTestId('source-unavailable')).toBeInTheDocument();
    await user.click(within(panel).getByRole('button', { name: 'Close source' }));
    await waitFor(() => {
      expect(screen.queryByTestId('source-panel')).toBeNull();
    });
  });

  it('treats a stream that ends without completion as a lost connection', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => finished(frame('message_start', START), frame('token', { delta: 'Cut' })),
    });
    await ask('Question');
    expect(await screen.findByTestId('turn-error')).toHaveTextContent('The connection was lost');
  });

  it('shows the refusal when the assistant became unavailable before sending', async () => {
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => problem(403, 'assistant_unavailable'),
    });
    await ask('Question');
    expect(await screen.findByTestId('turn-error')).toHaveTextContent(
      'you lost access to one of its knowledge bases',
    );
    expect(screen.queryByTestId('answer')).toBeNull();
    // The list and the history are reloaded after every attempt.
    await waitFor(() => {
      expect(requests(fetchMock, 'GET', `/conversations/${CONVERSATION_ID}/messages`).length).toBeGreaterThan(
        1,
      );
    });
  });

  it('reloads the history when the message was already sent', async () => {
    let saved = false;
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => {
        saved = true;
        return problem(409, 'message_already_sent', {
          user_message_id: START.user_message_id,
          assistant_message_id: START.assistant_message_id,
        });
      },
      [`GET /conversations/${CONVERSATION_ID}/messages`]: () =>
        page(
          saved
            ? [
                message(START.assistant_message_id, 'assistant', 'Saved answer'),
                message(START.user_message_id, 'user', 'Question'),
              ]
            : [],
        ),
    });
    await ask('Question');
    expect(await screen.findByText('Saved answer')).toBeInTheDocument();
    expect(screen.queryByTestId('turn-error')).toBeNull();
  });

  it('shows the history oldest first with saved citations and statuses', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m4', 'assistant', 'Second answer', { status: 'stopped' }),
        message('m3', 'user', 'Second question'),
        message('m2', 'assistant', 'First answer [c1]', { citations: [CITATION] }),
        message('m1', 'user', 'First question'),
      ]),
    });
    const transcript = await screen.findByTestId('transcript');
    await waitFor(() => {
      expect(transcript).toHaveTextContent(/First question.*First answer.*Second question.*Second answer/);
    });
    expect(screen.getByText('Stopped')).toBeInTheDocument();
    expect(within(transcript).getAllByTestId('citation-card')).toHaveLength(1);
    expect(screen.getByRole('heading', { name: 'Vacation rules' })).toBeInTheDocument();
  });

  it('keeps the history readable but blocks sending when the assistant is unavailable', async () => {
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}`]: jsonResponse(conversation(false)),
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([message('m1', 'user', 'Old question')]),
    });
    expect(await screen.findByTestId('assistant-unavailable')).toBeInTheDocument();
    expect(await screen.findByText('Old question')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(0);
  });

  it('shows that a foreign or deleted conversation does not exist', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}`]: problem(404, 'not_found'),
      [`GET /conversations/${CONVERSATION_ID}/messages`]: problem(404, 'not_found'),
    });
    expect(await screen.findByText('Cannot open the conversation')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Message' })).toBeNull();
  });

  it('walks an administrator through what the chat still needs', async () => {
    const admin = {
      ...MEMBER_SESSION,
      permissions: [...MEMBER_SESSION.permissions, 'assistants.manage', 'providers.read'],
    };
    const provider = {
      id: 'p1',
      name: 'OpenAI',
      provider_type: 'openai',
      base_url: 'https://api.openai.com/v1',
      has_secret: true,
      secret_hint: '••••1234',
      enabled: true,
      settings: { timeout_seconds: 60 },
      last_test: null,
      created_at: '2026-11-18T10:00:00Z',
      updated_at: '2026-11-18T10:00:00Z',
    };
    renderAt(
      '/chat',
      {
        'GET /assistants': page([]),
        'GET /providers': page([provider]),
        'GET /providers/p1/models': jsonResponse({ items: [] }),
        'GET /embedding-profiles': page([]),
      },
      admin,
    );
    const hints = await screen.findByTestId('setup-hints');
    expect(within(hints).getByRole('link', { name: 'Add chat model' })).toHaveAttribute(
      'href',
      '/admin/providers/p1',
    );
    expect(within(hints).getByRole('link', { name: 'Set up search' })).toHaveAttribute(
      'href',
      '/admin/embedding-profiles',
    );
    expect(within(hints).getByRole('link', { name: 'Create assistant' })).toHaveAttribute(
      'href',
      '/admin/assistants',
    );
    expect(screen.queryByText('Please contact your administrator.')).toBeNull();
  });

  it('offers no assistant when none is available', async () => {
    renderAt('/chat', {
      'GET /assistants': page([
        { ...ASSISTANT, availability: { available: false, reason: 'missing_kb_access' } },
      ]),
    });
    expect(await screen.findByTestId('no-assistants')).toHaveTextContent(
      'Please contact your administrator.',
    );
    expect(screen.queryByRole('textbox', { name: 'Message' })).toBeNull();
  });

  it('stops reading, not the answer, when the user leaves the conversation (ADR-039)', async () => {
    const stream = sse(frame('message_start', START));
    let signal: AbortSignal | null | undefined;
    const { router, fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': (init) => {
        signal = init?.signal;
        return stream.response;
      },
    });
    await ask('Question');
    await screen.findByRole('button', { name: 'Stop' });
    expect(signal?.aborted).toBe(false);
    await router.navigate('/assistants');
    await waitFor(() => {
      expect(signal?.aborted).toBe(true);
    });
    // Only the Stop button stops an answer.
    expect(requests(fetchMock, 'POST', '/stop')).toHaveLength(0);
  });

  it('follows an answer still being written when the user comes back to the chat', async () => {
    const run = sse(
      frame('message_start', START, '1-0'),
      frame('token', { delta: 'File the request ' }, '2-0'),
    );
    let followed: Request | undefined;
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message(START.assistant_message_id, 'assistant', '', {
          status: 'streaming',
          generation_run_id: START.generation_run_id,
          completed_at: null,
        }),
        message(START.user_message_id, 'user', 'How do I take a vacation?'),
      ]),
      [`GET /chat/runs/${START.generation_run_id}/stream`]: (_init, request) => {
        followed = request;
        return run.response;
      },
    });
    // The text written so far, live, with the question and the Stop button.
    expect(await screen.findByText('File the request')).toBeInTheDocument();
    expect(screen.getByText('How do I take a vacation?')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
    // From the first event: the whole answer so far.
    expect(followed?.headers.get('Last-Event-ID')).toBeNull();
    run.push(frame('token', { delta: 'two weeks ahead.' }, '3-0'));
    run.push(frame('message_complete', COMPLETE, '4-0'));
    run.close();
    expect(await screen.findByText('File the request two weeks ahead.')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    });
    // Followed once; the question is not sent again.
    expect(requests(fetchMock, 'GET', '/stream')).toHaveLength(1);
    expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(0);
  });

  it('reads the saved answer when the one being followed is already finished', async () => {
    let finishedRun = false;
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: () =>
        page([
          message(START.assistant_message_id, 'assistant', finishedRun ? 'Saved answer' : '', {
            status: finishedRun ? 'completed' : 'streaming',
            generation_run_id: START.generation_run_id,
          }),
          message(START.user_message_id, 'user', 'Question'),
        ]),
      [`GET /chat/runs/${START.generation_run_id}/stream`]: () => {
        finishedRun = true;
        return problem(409, 'generation_finished');
      },
    });
    expect(await screen.findByText('Saved answer')).toBeInTheDocument();
    expect(screen.queryByTestId('turn-error')).toBeNull();
  });

  it('follows the answer again after its last event when the connection drops', async () => {
    let followed: Request | undefined;
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () =>
        finished(frame('message_start', START, '1-0'), frame('token', { delta: 'File the request ' }, '2-0')),
      [`GET /chat/runs/${START.generation_run_id}/stream`]: (_init, request) => {
        followed = request;
        return finished(
          frame('token', { delta: 'two weeks ahead.' }, '3-0'),
          frame('message_complete', COMPLETE, '4-0'),
        );
      },
    });
    await ask('Question');
    expect(await screen.findByText('File the request two weeks ahead.')).toBeInTheDocument();
    expect(followed?.headers.get('Last-Event-ID')).toBe('2-0');
    expect(screen.queryByTestId('turn-error')).toBeNull();
  });

  it('shows the answer being written when another tab already asked in this chat', async () => {
    let refused = false;
    renderAt(`/chat/${CONVERSATION_ID}`, {
      'POST /chat/stream': () => {
        refused = true;
        return problem(409, 'generation_in_progress', { generation_run_id: START.generation_run_id });
      },
      [`GET /conversations/${CONVERSATION_ID}/messages`]: () =>
        page(
          refused
            ? [
                message(START.assistant_message_id, 'assistant', '', {
                  status: 'streaming',
                  generation_run_id: START.generation_run_id,
                }),
                message(START.user_message_id, 'user', 'Asked in another tab'),
              ]
            : [],
        ),
      [`GET /chat/runs/${START.generation_run_id}/stream`]: () =>
        finished(...ANSWER_FRAMES.map((text, index) => text.replace(/^/, `id: ${index + 1}-0\n`))),
    });
    await ask('Question');
    // The refused question gives way to the answer being written, followed from its first event.
    await waitFor(() => {
      expect(screen.getByTestId('transcript')).toHaveTextContent('Asked in another tab');
    });
    await waitFor(() => {
      expect(screen.getByTestId('transcript')).toHaveTextContent('File the request two weeks ahead');
    });
    expect(screen.queryByTestId('turn-error')).toBeNull();
  });

  it('sends with Enter but not with Shift+Enter, and not an empty message', async () => {
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, { 'POST /chat/stream': () => ANSWER });
    const user = userEvent.setup();
    const box = await screen.findByRole('textbox', { name: 'Message' });
    // The box is disabled until the conversation has loaded.
    await waitFor(() => {
      expect(box).toBeEnabled();
    });
    await user.type(box, '   {Enter}');
    await user.type(box, 'line one{Shift>}{Enter}{/Shift}line two');
    expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(0);
    expect(box).toHaveValue('   line one\nline two');
    await user.type(box, '{Enter}');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body.content).toBe('line one\nline two');
  });

  it('opens an empty message box one line tall on a phone, without the desktop sidebar squeezing it', async () => {
    setViewportWidth(PHONE_WIDTH);
    // With the desktop sidebar beside it the box is a few pixels wide and the placeholder wraps into many lines.
    stubComposerLayout({ scrollHeight: () => (document.querySelector('aside') === null ? 42 : 600) });
    renderAt(`/chat/${CONVERSATION_ID}`);
    const box = await screen.findByRole('textbox', { name: 'Message' });
    await screen.findByRole('heading', { name: 'Vacation rules' });
    expect(screen.getByRole('button', { name: 'Open menu' })).toBeVisible();
    expect(box.style.height).toBe('42px');
  });

  it('fits the message box again when its width changes, but not when only its height does', async () => {
    const resize = stubResizeObserver();
    let width = 120;
    let lines = 3;
    stubComposerLayout({ clientWidth: () => width, scrollHeight: () => 16 + 26 * lines });
    renderAt(`/chat/${CONVERSATION_ID}`);
    const box = await screen.findByRole('textbox', { name: 'Message' });
    expect(box.style.height).toBe('94px');

    // Wider: the placeholder fits on one line.
    width = 320;
    lines = 1;
    resize(box);
    await waitFor(() => {
      expect(box.style.height).toBe('42px');
    });

    // The box's own new height is reported as a resize too: it does not measure again.
    lines = 2;
    resize(box);
    await nextFrame();
    expect(box.style.height).toBe('42px');

    // Narrower than ever: the height stays within the limit and the text scrolls.
    width = 40;
    lines = 30;
    resize(box);
    await waitFor(() => {
      expect(box.style.height).toBe('220px');
    });
  });

  it('offers a new chat and the chat list only with chat.use', async () => {
    const { fetchMock } = renderAt('/assistants', {}, { ...MEMBER_SESSION, permissions: [] });
    await screen.findByTestId('current-user');
    expect(screen.queryByRole('link', { name: 'New chat' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Back to chat' })).toBeNull();
    expect(requests(fetchMock, 'GET', '/conversations')).toHaveLength(0);
  });

  it('starts a chat with the assistant chosen on the assistants page', async () => {
    const { router } = renderAt('/assistants');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('link', { name: 'Start chat' }));
    expect(router.state.location.pathname).toBe('/chat');
    expect(router.state.location.search).toBe(`?assistant=${ASSISTANT_ID}`);
    expect(await screen.findByRole('combobox')).toHaveAttribute('data-value', ASSISTANT_ID);
    expect(screen.getByRole('link', { name: 'New chat' })).toHaveAttribute('href', '/chat');
  });
});

/** Selects the whole content of an element, as a mouse drag or Shift+arrows would, and lets go. */
function select(element: Node, focus: Node = element) {
  const range = document.createRange();
  range.setStart(element, 0);
  range.setEnd(focus, focus.childNodes.length);
  const selection = document.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
  fireEvent.mouseUp(element);
}

const QUOTED_HISTORY = page([
  message('m2', 'assistant', 'File it two weeks ahead [c1].', { citations: [CITATION] }),
  message('m1', 'user', 'When do I file?'),
]);

describe('quoting a selection', () => {
  afterEach(() => {
    document.getSelection()?.removeAllRanges();
  });

  it('quotes part of an answer into the composer and sends it above the question', async () => {
    const stream = sse(frame('message_start', START), frame('token', { delta: 'Yes.' }));
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
      'POST /chat/stream': () => stream.response,
    });
    const answer = await screen.findByTestId('answer');
    select(answer);

    const toolbar = await screen.findByRole('toolbar', { name: 'Selected text' });
    expect(
      within(toolbar)
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['Start a new chat', 'Quote', 'Copy']);
    fireEvent.click(within(toolbar).getByRole('button', { name: 'Quote' }));
    expect(screen.queryByRole('toolbar')).toBeNull();

    // The citation marker is not part of the quote.
    const quote = await screen.findByRole('group', { name: 'Quote' });
    expect(quote).toHaveTextContent('File it two weeks ahead.');
    const box = screen.getByRole('textbox', { name: 'Message' });
    await waitFor(() => {
      expect(box).toHaveFocus();
    });
    await userEvent.setup().type(box, 'Is that calendar days?{Enter}');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body.content).toBe('> File it two weeks ahead.\n\nIs that calendar days?');
    // The quote went with the question: the composer is empty again, the question shows it above itself.
    const quotes = screen.getAllByTestId('quote');
    expect(quotes).toHaveLength(1);
    expect(quotes[0]?.closest('[data-testid="transcript"]')).not.toBeNull();
    expect(screen.getAllByTestId('question').at(-1)).toHaveTextContent(/^Is that calendar days\?$/);
  });

  it('removes a quote from the composer with its button', async () => {
    const { fetchMock } = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
      'POST /chat/stream': () => ANSWER,
    });
    select(await screen.findByTestId('answer'));
    fireEvent.click(await screen.findByRole('button', { name: 'Quote' }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Remove the quote' }));
    expect(screen.queryByTestId('quote')).toBeNull();
    await ask('Plain question');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body.content).toBe('Plain question');
  });

  it('counts the quote in the message limit', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m2', 'assistant', 'x'.repeat(7990)),
        message('m1', 'user', 'Long?'),
      ]),
    });
    select(await screen.findByTestId('answer'));
    fireEvent.click(await screen.findByRole('button', { name: 'Quote' }));
    const box = screen.getByRole('textbox', { name: 'Message' });
    fireEvent.change(box, { target: { value: 'Why so long?' } });
    expect(await screen.findByText(/8006 of 8000/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  });

  it('starts a new chat with the same assistant and the quote in its composer', async () => {
    const { router } = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    select(await screen.findByTestId('answer'));
    fireEvent.click(await screen.findByRole('button', { name: 'Start a new chat' }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/chat');
    });
    expect(router.state.location.search).toBe(`?assistant=${ASSISTANT_ID}`);
    expect(await screen.findByRole('combobox')).toHaveAttribute('data-value', ASSISTANT_ID);
    expect(screen.getByRole('group', { name: 'Quote' })).toHaveTextContent('File it two weeks ahead.');

    // Any other way to a new chat starts without the quote.
    await userEvent.setup().click(screen.getByRole('link', { name: 'New chat' }));
    await waitFor(() => {
      expect(screen.queryByTestId('quote')).toBeNull();
    });
  });

  it('offers no new chat when the assistant can no longer be used', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}`]: jsonResponse(conversation(false)),
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    await screen.findByTestId('assistant-unavailable');
    select(screen.getByTestId('answer'));
    const toolbar = await screen.findByRole('toolbar');
    expect(within(toolbar).queryByRole('button', { name: 'Start a new chat' })).toBeNull();
    expect(within(toolbar).getByRole('button', { name: 'Quote' })).toBeInTheDocument();
  });

  it('copies the selection once with one confirmation', async () => {
    const user = userEvent.setup();
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    select(await screen.findByTestId('answer'));
    fireEvent.click(within(await screen.findByRole('toolbar')).getByRole('button', { name: 'Copy' }));
    expect(screen.queryByRole('toolbar')).toBeNull();
    await waitFor(async () => {
      expect(await navigator.clipboard.readText()).toBe('File it two weeks ahead.');
    });
    expect(await screen.findByText('Copied')).toBeInTheDocument();
    // Copying again while the confirmation shows adds no second one.
    await user.click(screen.getByRole('button', { name: 'Copy' }));
    await waitFor(async () => {
      expect(await navigator.clipboard.readText()).toBe('File it two weeks ahead.');
    });
    expect(screen.getAllByText('Copied')).toHaveLength(1);
  });

  it('works on questions too, but not across messages or outside the transcript', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    const answer = await screen.findByTestId('answer');
    const question = screen.getByTestId('question');

    select(question, answer);
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(screen.queryByRole('toolbar')).toBeNull();

    select(screen.getByRole('heading', { name: 'Vacation rules' }));
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(screen.queryByRole('toolbar')).toBeNull();

    select(question);
    expect(await screen.findByRole('toolbar')).toBeInTheDocument();
  });

  it('goes away on Esc, a click elsewhere, scrolling and a cleared selection', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    const answer = await screen.findByTestId('answer');

    select(answer);
    await screen.findByRole('toolbar');
    fireEvent.keyDown(document, { key: 'Escape' });
    fireEvent.keyUp(document, { key: 'Escape' });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(screen.queryByRole('toolbar')).toBeNull();

    select(answer);
    await screen.findByRole('toolbar');
    fireEvent.mouseDown(screen.getByRole('textbox', { name: 'Message' }));
    expect(screen.queryByRole('toolbar')).toBeNull();

    select(answer);
    await screen.findByRole('toolbar');
    fireEvent.scroll(screen.getByTestId('transcript').parentElement!);
    expect(screen.queryByRole('toolbar')).toBeNull();

    select(answer);
    await screen.findByRole('toolbar');
    document.getSelection()?.removeAllRanges();
    fireEvent(document, new Event('selectionchange'));
    await waitFor(() => {
      expect(screen.queryByRole('toolbar')).toBeNull();
    });
  });

  it('is reached and used with the keyboard', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: QUOTED_HISTORY,
    });
    const answer = await screen.findByTestId('answer');
    const range = document.createRange();
    range.selectNodeContents(answer);
    document.getSelection()?.addRange(range);
    // Shift+arrows end with a key release.
    fireEvent.keyUp(document, { key: 'ArrowRight', shiftKey: true });
    const toolbar = await screen.findByRole('toolbar');

    fireEvent.keyDown(document, { key: 'Tab' });
    const buttons = within(toolbar).getAllByRole('button');
    expect(buttons[0]).toHaveFocus();
    fireEvent.keyDown(buttons[0]!, { key: 'ArrowRight' });
    expect(buttons[1]).toHaveFocus();
    fireEvent.keyDown(buttons[1]!, { key: 'ArrowLeft' });
    fireEvent.keyDown(buttons[0]!, { key: 'ArrowLeft' });
    expect(buttons[2]).toHaveFocus();

    // Enter on a focused button presses it.
    fireEvent.click(buttons[1]!);
    expect(await screen.findByRole('group', { name: 'Quote' })).toBeInTheDocument();
  });

  it('shows a saved quote above its question in the history', async () => {
    renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
        message('m1', 'user', '> Line one\n>\n> Line two\n\nWhat does it mean?'),
      ]),
    });
    const question = await screen.findByTestId('question');
    expect(question).toHaveTextContent(/^What does it mean\?$/);
    expect(screen.getByTestId('quote').textContent).toBe('Line one\n\nLine two');
  });
});

describe('source panel', () => {
  const SECOND_CHUNK = '0190a000-0000-7000-8000-000000000104';
  const SECOND: Citation = {
    ...CITATION,
    citation_id: 'c2',
    chunk_id: SECOND_CHUNK,
    filename: 'policy.pdf',
    page: 9,
    section: 'Approval',
    snippet: 'A manager approves the request.',
    viewer_route: `/documents/${CITATION.document_id}/versions/${CITATION.document_version_id}/chunks/${SECOND_CHUNK}/view`,
  };
  const viewOf = (citation: Citation, content: string) => ({
    [`GET /documents/${citation.document_id}/versions/${citation.document_version_id}/chunks/${citation.chunk_id}/view`]:
      jsonResponse({
        document: { id: citation.document_id, filename: citation.filename, mime_type: 'application/pdf' },
        version: {
          id: citation.document_version_id,
          version_number: 1,
          is_current: true,
          original_viewable: false,
        },
        chunk: {
          id: citation.chunk_id,
          content,
          page_start: citation.page,
          page_end: citation.page,
          section_path: [citation.section],
          sheet_name: null,
          row_start: null,
          row_end: null,
        },
        context: { before: [], after: [] },
      }),
  });

  function renderCited(session: unknown = MEMBER_SESSION) {
    return renderAt(
      `/chat/${CONVERSATION_ID}`,
      {
        [`GET /conversations/${CONVERSATION_ID}/messages`]: page([
          message('m2', 'assistant', 'Two weeks [c1], approved by a manager [c2].', {
            citations: [CITATION, SECOND],
          }),
          message('m1', 'user', 'When?'),
        ]),
        ...viewOf(CITATION, 'Vacation requests are filed two weeks ahead.'),
        ...viewOf(SECOND, 'A manager approves the request.'),
      },
      session,
    );
  }

  async function openFirst() {
    const user = userEvent.setup();
    const link = await screen.findByRole('link', { name: 'Source 1: handbook.pdf' });
    await user.click(link);
    const panel = await screen.findByTestId('source-panel');
    expect(await within(panel).findByTestId('cited-passage')).toHaveTextContent('two weeks ahead');
    return { user, link, panel };
  }

  it('opens beside the chat: the conversation and the message box stay in use', async () => {
    const { router } = renderCited();
    const { user, panel } = await openFirst();

    // A column of the page, not a dialog over it: nothing of the chat is hidden or blocked.
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('complementary', { name: 'Source' })).toContainElement(panel);
    expect(screen.getByTestId('transcript')).toBeVisible();
    expect(screen.getByTestId('source-panel-space')).toHaveAttribute('data-state', 'open');
    expect(within(panel).getByRole('button', { name: 'Close source' })).toHaveFocus();
    const box = screen.getByRole('textbox', { name: 'Message' });
    expect(box).toBeEnabled();
    await user.type(box, 'And sick leave?');
    expect(box).toHaveValue('And sick leave?');
    expect(screen.getByTestId('source-panel')).toBe(panel);
    expect(router.state.location.pathname).toBe(`/chat/${CONVERSATION_ID}`);
  });

  it('closes with its button and gives the focus back to the link that opened it', async () => {
    renderCited();
    const { user, link, panel } = await openFirst();
    await user.click(within(panel).getByRole('button', { name: 'Close source' }));
    expect(screen.getByTestId('source-panel-space')).toHaveAttribute('data-state', 'closed');
    expect(link).toHaveFocus();
    // The passage stays while the panel slides away, then goes.
    await waitFor(() => {
      expect(screen.queryByTestId('source-panel')).toBeNull();
    });
    expect(screen.queryByRole('complementary', { name: 'Source' })).toBeNull();
  });

  it('closes with Esc, but not when Esc closes something above it first', async () => {
    renderCited();
    const { user, link } = await openFirst();
    // The selection toolbar takes Esc first (it calls preventDefault): the panel stays.
    const used = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    used.preventDefault();
    window.dispatchEvent(used);
    expect(screen.getByTestId('source-panel-space')).toHaveAttribute('data-state', 'open');

    await user.keyboard('{Escape}');
    expect(screen.getByTestId('source-panel-space')).toHaveAttribute('data-state', 'closed');
    expect(link).toHaveFocus();
    await waitFor(() => {
      expect(screen.queryByTestId('source-panel')).toBeNull();
    });
  });

  it('switches to another source without closing', async () => {
    const { fetchMock } = renderCited();
    const { user, panel } = await openFirst();
    await user.click(screen.getByRole('link', { name: 'Source 2: policy.pdf' }));
    await waitFor(() => {
      expect(within(panel).getByTestId('cited-passage')).toHaveTextContent('A manager approves the request.');
    });
    // The same panel, never closed in between.
    expect(screen.getByTestId('source-panel')).toBe(panel);
    expect(screen.getByTestId('source-panel-space')).toHaveAttribute('data-state', 'open');
    expect(requests(fetchMock, 'GET', `/chunks/${SECOND_CHUNK}/view`)).toHaveLength(1);
  });

  it('opens over the chat, full screen, on a phone', async () => {
    setViewportWidth(PHONE_WIDTH);
    renderCited();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('link', { name: 'Source 1: handbook.pdf' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveAttribute('data-testid', 'source-panel');
    expect(await within(dialog).findByTestId('cited-passage')).toHaveTextContent('two weeks ahead');
    // No room for two columns: the chat waits behind the panel.
    expect(screen.queryByRole('textbox', { name: 'Message' })).toBeNull();
    expect(screen.queryByTestId('source-panel-space')).toBeNull();
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeInTheDocument();
  });

  it('resizes with the keyboard and remembers the width', async () => {
    renderCited();
    const { user } = await openFirst();
    const handle = screen.getByRole('separator', { name: 'Resize source panel' });
    expect(handle).toHaveAttribute('aria-valuenow', '42');
    handle.focus();
    // The handle sits at the panel's start: left makes the panel wider.
    await user.keyboard('{ArrowLeft}{ArrowLeft}');
    expect(handle).toHaveAttribute('aria-valuenow', '46');
    await user.keyboard('{ArrowRight}');
    expect(handle).toHaveAttribute('aria-valuenow', '44');
    await user.keyboard('{End}');
    expect(handle).toHaveAttribute('aria-valuenow', '70');
    expect(window.localStorage.getItem('plummy.ui.sourcePanelWidth')).toBe('0.700');
    // Double click: back to the default.
    await user.dblClick(handle);
    expect(handle).toHaveAttribute('aria-valuenow', '42');
  });

  it('opens at the width remembered earlier', async () => {
    window.localStorage.setItem('plummy.ui.sourcePanelWidth', '0.5');
    renderCited();
    await openFirst();
    expect(screen.getByRole('separator', { name: 'Resize source panel' })).toHaveAttribute(
      'aria-valuenow',
      '50',
    );
  });

  it('resizes by dragging the handle', async () => {
    renderCited();
    await openFirst();
    const handle = screen.getByRole('separator', { name: 'Resize source panel' });
    // jsdom has no layout: the page beside the sidebar is 1000px wide here.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 1000, height: 800 }),
    );
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 580 });
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 450 });
    expect(handle).toHaveAttribute('aria-valuenow', '55');
    // Not past the narrowest chat column (380px of 1000px).
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 100 });
    expect(handle).toHaveAttribute('aria-valuenow', '62');
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 100 });
    expect(window.localStorage.getItem('plummy.ui.sourcePanelWidth')).toBe('0.620');
    // Moving the pointer after the button is released resizes nothing.
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 700 });
    expect(handle).toHaveAttribute('aria-valuenow', '62');
  });

  it('mirrors the panel in Arabic: it opens at the left and grows to the right', async () => {
    try {
      renderCited({ ...MEMBER_SESSION, user: { ...MEMBER_SESSION.user, locale: 'ar' } });
      await waitFor(() => {
        expect(document.documentElement.dir).toBe('rtl');
      });
      const user = userEvent.setup();
      const [marker] = await screen.findAllByRole('link', { name: /handbook\.pdf/ });
      await user.click(marker!);
      const handle = await screen.findByRole('separator');
      handle.focus();
      await user.keyboard('{ArrowRight}');
      expect(handle).toHaveAttribute('aria-valuenow', '44');
      await user.keyboard('{ArrowLeft}{ArrowLeft}');
      expect(handle).toHaveAttribute('aria-valuenow', '40');
    } finally {
      document.documentElement.dir = '';
      document.documentElement.lang = '';
    }
  });
});

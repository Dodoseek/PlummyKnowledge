import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import {
  chooseOption,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  requestOf,
} from '../../test/utils';

const ASSISTANT_ID = '0190a000-0000-7000-8000-000000000201';
const CONVERSATION_ID = '0190a000-0000-7000-8000-000000000301';
const MAIN = {
  id: '0190a000-0000-7000-8000-000000000601',
  name: 'GPT Main',
  model_id: 'gpt-main',
  default: true,
};
const MINI = {
  id: '0190a000-0000-7000-8000-000000000602',
  name: 'Fast',
  model_id: 'gpt-mini',
  default: false,
};

const assistant = (models: unknown[]) => ({
  id: ASSISTANT_ID,
  name: 'HR helper',
  description: null,
  availability: { available: true, reason: null },
  models,
});
const page = (items: unknown[]) => jsonResponse({ items, next_cursor: null, has_more: false });
const START = {
  conversation_id: CONVERSATION_ID,
  user_message_id: '0190a000-0000-7000-8000-000000000401',
  assistant_message_id: '0190a000-0000-7000-8000-000000000402',
  generation_run_id: '0190a000-0000-7000-8000-000000000501',
  created_at: '2026-11-25T10:00:00Z',
};
const frame = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const answer = () =>
  new Response(
    frame('message_start', START) +
      frame('token', { delta: 'Done.' }) +
      frame('message_complete', {
        assistant_message_id: START.assistant_message_id,
        finish_reason: 'stop',
        citation_ids: [],
        usage: { prompt_tokens: 1, completion_tokens: 1 },
      }),
    { headers: { 'Content-Type': 'text/event-stream' } },
  );
const LIMITS = {
  items: [
    {
      scope: 'instance',
      period: 'month',
      hard: false,
      used_percent: 40,
      resets_at: '2027-01-01T00:00:00Z',
      amount: null,
      spent: null,
      currency: null,
    },
    {
      scope: 'user',
      period: 'month',
      hard: true,
      used_percent: 85,
      resets_at: '2027-01-01T00:00:00Z',
      amount: '20.000000000000',
      spent: '17.000000000000',
      currency: 'USD',
    },
  ],
};

function renderAt(path: string, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(MEMBER_SESSION),
    'GET /assistants': page([assistant([MAIN, MINI])]),
    'GET /me/usage/limits': jsonResponse({ items: [] }),
    'POST /chat/stream': () => answer(),
    [`GET /conversations/${CONVERSATION_ID}/messages`]: page([]),
    ...handlers,
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return fetchMock;
}

function requests(fetchMock: ReturnType<typeof mockApi>, method: string, pathname: string): Request[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(pathname));
}

async function send(question: string) {
  const user = userEvent.setup();
  const box = await screen.findByRole('textbox', { name: 'Message' });
  await user.type(box, `${question}{Enter}`);
  return user;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('chat model and limits (ADR-038)', () => {
  it('shows the main model and sends the model chosen under the message box', async () => {
    const fetchMock = renderAt('/chat');
    const model = await screen.findByRole('combobox', { name: 'Model' });
    expect(model).toHaveAttribute('data-value', MAIN.id);
    const user = userEvent.setup();
    await chooseOption(user, model, /Fast/);
    expect(model).toHaveAttribute('data-value', MINI.id);
    await send('Which model?');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body.model_config_id).toBe(MINI.id);
    // The limits follow the chosen model.
    await waitFor(() => {
      const asked = requests(fetchMock, 'GET', '/me/usage/limits').map((r) => new URL(r.url).searchParams);
      expect(asked.some((params) => params.get('model_config_id') === MINI.id)).toBe(true);
    });
  });

  it('sends no model when nothing was chosen', async () => {
    const fetchMock = renderAt('/chat');
    await screen.findByRole('combobox', { name: 'Model' });
    await send('Hello');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body).not.toHaveProperty('model_config_id');
  });

  it('names a single model without a list', async () => {
    renderAt('/chat', { 'GET /assistants': page([assistant([MAIN])]) });
    expect(await screen.findByTestId('chat-model')).toHaveTextContent('GPT Main');
    expect(screen.queryByRole('combobox', { name: 'Model' })).not.toBeInTheDocument();
  });

  it('shows no ring without limits', async () => {
    const fetchMock = renderAt('/chat');
    await screen.findByRole('combobox', { name: 'Model' });
    await waitFor(() => {
      expect(requests(fetchMock, 'GET', '/me/usage/limits').length).toBeGreaterThan(0);
    });
    expect(screen.queryByTestId('chat-limit-ring')).not.toBeInTheDocument();
  });

  it('shows the fullest limit as a ring and every limit on click', async () => {
    renderAt('/chat', { 'GET /me/usage/limits': jsonResponse(LIMITS) });
    const ring = await screen.findByRole('button', {
      name: 'Spending limits: 85% used',
    });
    const user = userEvent.setup();
    await user.click(ring);
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveAccessibleName('Spending limits');
    // The monthly limits are set: their period title and reset time, then one line per limit that is set.
    const monthly = within(dialog).getByTestId('chat-limit-period-month');
    expect(within(monthly).getByText('Monthly')).toBeInTheDocument();
    expect(within(monthly).getByText(/^Resets /)).toBeInTheDocument();
    expect(within(dialog).queryByTestId('chat-limit-provider')).not.toBeInTheDocument();
    const own = within(dialog).getByTestId('chat-limit-user');
    expect(own).toHaveTextContent(/^Your limit \$17\.00 of \$20\.00 · 85%/);
    const organization = within(dialog).getByTestId('chat-limit-instance');
    expect(organization).toHaveTextContent(/^Organization 40%/);
    expect(organization).not.toHaveTextContent('$');
    expect(within(dialog).getAllByRole('progressbar')).toHaveLength(2);
  });

  it('keeps the model of an open conversation', async () => {
    const fetchMock = renderAt(`/chat/${CONVERSATION_ID}`, {
      [`GET /conversations/${CONVERSATION_ID}`]: jsonResponse({
        id: CONVERSATION_ID,
        title: 'Vacation',
        title_source: 'auto',
        assistant: { id: ASSISTANT_ID, name: 'HR helper', available: true },
        model_config_id: MINI.id,
        created_at: '2026-11-25T10:00:00Z',
        updated_at: '2026-11-25T10:00:00Z',
        last_message_at: '2026-11-25T10:00:00Z',
      }),
      [`GET /assistants/${ASSISTANT_ID}`]: jsonResponse(assistant([MAIN, MINI])),
    });
    const model = await screen.findByRole('combobox', { name: 'Model' });
    await waitFor(() => {
      expect(model).toHaveAttribute('data-value', MINI.id);
    });
    await send('Next question');
    await waitFor(() => {
      expect(requests(fetchMock, 'POST', '/chat/stream')).toHaveLength(1);
    });
    // The conversation keeps its model on the server: nothing to send.
    const body = (await requests(fetchMock, 'POST', '/chat/stream')[0]?.json()) as Record<string, unknown>;
    expect(body).not.toHaveProperty('model_config_id');
    expect(body.conversation_id).toBe(CONVERSATION_ID);
  });
});

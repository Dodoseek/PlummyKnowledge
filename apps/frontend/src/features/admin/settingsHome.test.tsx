import { render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { INITIALIZED, jsonResponse, mockApi, problem, requestOf, SESSION } from '../../test/utils';

const SETUP_ADMIN = {
  ...SESSION,
  permissions: [
    'chat.use',
    'users.read',
    'groups.read',
    'providers.read',
    'knowledge_bases.manage',
    'assistants.manage',
    'usage.read',
    'jobs.read',
    'audit.read',
    'system.mail.manage',
    'system.connectors.manage',
  ],
};

const PROVIDER = {
  id: '0190a000-0000-7000-8000-000000000030',
  name: 'Local',
  provider_type: 'ollama',
  base_url: 'http://ollama:11434',
  has_secret: false,
  secret_hint: null,
  enabled: true,
  settings: { timeout_seconds: 60 },
  last_test: null,
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
};
const CHAT = {
  id: '0190a000-0000-7000-8000-000000000031',
  provider_id: PROVIDER.id,
  model_id: 'qwen3',
  display_name: null,
  kind: 'chat',
  context_window: 32000,
  max_output_tokens: 4096,
  enabled: true,
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
};
const PROFILE = {
  id: '0190a000-0000-7000-8000-000000000040',
  name: 'Standard search',
  provider_id: PROVIDER.id,
  model_id: 'bge-m3',
  dimensions: 1024,
  distance_metric: 'cosine',
  normalize: true,
  max_input_tokens: null,
  status: 'active',
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
};
const kb = (indexed: number) => ({
  id: '0190a000-0000-7000-8000-000000000050',
  name: 'HR',
  description: null,
  embedding_profile_id: PROFILE.id,
  indexing: { documents_total: indexed, indexed, processing: 0, failed: 0 },
  my_access_level: 'manage',
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
});
const assistant = (overrides: Record<string, unknown> = {}) => ({
  id: '0190a000-0000-7000-8000-000000000060',
  name: 'HR helper',
  description: null,
  instructions: '',
  model_config_id: CHAT.id,
  embedding_profile_id: PROFILE.id,
  knowledge_base_ids: [kb(1).id],
  retrieval: {
    top_k: 8,
    vector_top_k: 40,
    keyword_top_k: 40,
    rrf_k: 60,
    vector_weight: 1,
    keyword_weight: 0.1,
  },
  limits: { max_context_tokens: 8000, max_history_messages: 10, max_output_tokens: 1024 },
  status: 'active',
  availability: { available: true, reason: null },
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
  ...overrides,
});
const CONVERSATION = {
  id: '0190a000-0000-7000-8000-000000000070',
  title: 'Vacation policy',
  title_source: 'generated',
  assistant: { id: assistant().id, name: 'HR helper', available: true },
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
  last_message_at: '2026-11-18T10:00:00Z',
};

const page = (items: unknown[]) => jsonResponse({ items, next_cursor: null, has_more: false });

const FRESH = {
  'GET /providers': page([]),
  'GET /embedding-profiles': page([]),
  'GET /knowledge-bases': page([]),
  'GET /assistants': page([]),
};

const READY_BUT_UNUSED = {
  'GET /providers': page([PROVIDER]),
  [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [CHAT] }),
  'GET /embedding-profiles': page([PROFILE]),
  'GET /knowledge-bases': page([kb(3)]),
  'GET /assistants': page([assistant()]),
};

function renderSettings(session: unknown, handlers: Parameters<typeof mockApi>[0]) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /health/ready': jsonResponse({ status: 'ready' }),
    ...handlers,
  });
  const router = createMemoryRouter(routes, { initialEntries: ['/admin'] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return fetchMock;
}

const requestedPaths = (fetchMock: ReturnType<typeof mockApi>) =>
  fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname.replace(/^\/api\/v1/, ''));

describe('settings home', () => {
  it('groups the sections into categories with headings, in order', async () => {
    renderSettings(SETUP_ADMIN, FRESH);
    const ai = await screen.findByTestId('admin-category-ai');
    expect(within(ai).getByRole('heading', { level: 2, name: 'AI' })).toBeInTheDocument();
    expect(within(ai).getByRole('link', { name: 'AI providers' })).toHaveAttribute(
      'href',
      '/admin/providers',
    );
    expect(within(ai).getByRole('link', { name: 'Analytics' })).toHaveAttribute('href', '/admin/usage');
    const knowledge = screen.getByTestId('admin-category-knowledge');
    expect(within(knowledge).getByRole('link', { name: 'Knowledge bases' })).toBeInTheDocument();
    expect(within(knowledge).getByRole('link', { name: 'Assistants' })).toBeInTheDocument();
    const access = screen.getByTestId('admin-category-access');
    expect(within(access).getByRole('heading', { name: 'Users and access' })).toBeInTheDocument();
    expect(within(access).getByRole('link', { name: 'Users' })).toBeInTheDocument();
    expect(within(access).getByRole('link', { name: 'Groups' })).toBeInTheDocument();
    const integrations = screen.getByTestId('admin-category-integrations');
    expect(within(integrations).getByRole('link', { name: 'Mail' })).toBeInTheDocument();
    const system = screen.getByTestId('admin-category-system');
    expect(within(system).getByRole('link', { name: 'Jobs' })).toBeInTheDocument();
    expect(within(system).getByRole('link', { name: 'Audit log' })).toBeInTheDocument();
    // Embedding profiles stay apart, under advanced settings, not in the AI category.
    expect(within(ai).queryByRole('link', { name: 'Embedding profiles' })).toBeNull();
    expect(
      within(screen.getByTestId('advanced-sections')).getByRole('link', { name: 'Embedding profiles' }),
    ).toBeInTheDocument();
    const order = screen
      .getAllByTestId(/^admin-category-/)
      .map((element) => element.getAttribute('data-testid'));
    expect(order).toEqual([
      'admin-category-ai',
      'admin-category-knowledge',
      'admin-category-access',
      'admin-category-integrations',
      'admin-category-system',
    ]);
  });

  it('leaves out categories without a section the session may open', async () => {
    renderSettings({ ...SESSION, permissions: ['chat.use', 'jobs.read'] }, {});
    expect(await screen.findByTestId('admin-category-system')).toBeInTheDocument();
    expect(screen.queryByTestId('admin-category-ai')).toBeNull();
    expect(screen.queryByTestId('admin-category-access')).toBeNull();
  });

  it('starts a fresh installation at the provider step', async () => {
    renderSettings(SETUP_ADMIN, FRESH);
    const card = await screen.findByTestId('getting-started');
    expect(within(card).getByRole('heading', { name: 'Getting started' })).toBeInTheDocument();
    expect(screen.getByTestId('getting-started-progress')).toHaveTextContent('0 of 5');
    expect(within(card).getByRole('link', { name: 'Add a provider' })).toHaveAttribute(
      'href',
      '/admin/providers',
    );
    expect(within(card).getByRole('link', { name: 'Open the chat' })).toHaveAttribute('href', '/chat');
    for (const id of ['provider', 'search', 'knowledgeBase', 'assistant', 'chat']) {
      expect(screen.getByTestId(`getting-started-${id}`)).toHaveAttribute('data-done', 'false');
    }
  });

  it('marks finished steps and leads to the first open one', async () => {
    renderSettings(SETUP_ADMIN, {
      ...READY_BUT_UNUSED,
      // Disabled, and active without knowledge bases: neither answers questions about documents.
      'GET /assistants': page([assistant({ status: 'disabled' }), assistant({ knowledge_base_ids: [] })]),
    });
    expect(await screen.findByTestId('getting-started-progress')).toHaveTextContent('3 of 5');
    for (const id of ['provider', 'search', 'knowledgeBase']) {
      const step = screen.getByTestId(`getting-started-${id}`);
      expect(step).toHaveAttribute('data-done', 'true');
      expect(within(step).queryByRole('link')).toBeNull();
    }
    expect(
      within(screen.getByTestId('getting-started-assistant')).getByRole('link', {
        name: 'Create an assistant',
      }),
    ).toHaveAttribute('href', '/admin/assistants');
  });

  it('does not count a knowledge base with no indexed documents', async () => {
    renderSettings(SETUP_ADMIN, { ...READY_BUT_UNUSED, 'GET /knowledge-bases': page([kb(0)]) });
    const step = await screen.findByTestId('getting-started-knowledgeBase');
    expect(step).toHaveAttribute('data-done', 'false');
    expect(within(step).getByRole('link', { name: 'Open knowledge bases' })).toHaveAttribute(
      'href',
      '/knowledge-bases',
    );
  });

  it('waits only for the first question once everything is set up', async () => {
    renderSettings(SETUP_ADMIN, READY_BUT_UNUSED);
    expect(await screen.findByTestId('getting-started-progress')).toHaveTextContent('4 of 5');
    expect(screen.getByTestId('getting-started-chat')).toHaveAttribute('data-done', 'false');
  });

  it('disappears after the first conversation without reading the setup state', async () => {
    const fetchMock = renderSettings(SETUP_ADMIN, {
      ...READY_BUT_UNUSED,
      'GET /conversations': page([CONVERSATION]),
    });
    expect(await screen.findByTestId('admin-category-ai')).toBeInTheDocument();
    await waitFor(() => {
      expect(requestedPaths(fetchMock)).toContain('/conversations');
    });
    expect(screen.queryByTestId('getting-started')).toBeNull();
    for (const path of ['/providers', '/embedding-profiles', '/knowledge-bases', '/assistants']) {
      expect(requestedPaths(fetchMock)).not.toContain(path);
    }
  });

  it('is not shown, and reads nothing, without every setup permission', async () => {
    const fetchMock = renderSettings(
      { ...SESSION, permissions: ['chat.use', 'providers.read', 'knowledge_bases.manage'] },
      FRESH,
    );
    expect(await screen.findByTestId('admin-category-ai')).toBeInTheDocument();
    expect(screen.queryByTestId('getting-started')).toBeNull();
    expect(requestedPaths(fetchMock)).not.toContain('/providers');
    expect(requestedPaths(fetchMock)).not.toContain('/assistants');
  });

  it('is not shown when the setup state cannot be read', async () => {
    const fetchMock = renderSettings(SETUP_ADMIN, {
      ...FRESH,
      'GET /assistants': problem(500, 'internal_error'),
    });
    await waitFor(() => {
      expect(requestedPaths(fetchMock)).toContain('/assistants');
    });
    expect(await screen.findByTestId('admin-category-ai')).toBeInTheDocument();
    expect(screen.queryByTestId('getting-started')).toBeNull();
  });
});

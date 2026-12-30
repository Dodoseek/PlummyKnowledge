import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import {
  accountMenuItem,
  ADMIN_SESSION,
  browserStorageDump,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  optionLabels,
  requestOf,
  chooseOption,
} from '../../test/utils';

const PROVIDER_ADMIN = {
  ...ADMIN_SESSION,
  permissions: [...ADMIN_SESSION.permissions, 'providers.read', 'providers.manage'],
};
const PROVIDER_READER = { ...MEMBER_SESSION, permissions: ['chat.use', 'providers.read'] };

const API_KEY = 'sk-test-key-typed-in-the-browser-1234'; // fake test value; secret-scan: allow

const PROVIDER = {
  id: '0190a000-0000-7000-8000-000000000030',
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

const OLLAMA = {
  ...PROVIDER,
  id: '0190a000-0000-7000-8000-000000000031',
  name: 'Local',
  provider_type: 'ollama',
  base_url: 'http://ollama:11434',
  has_secret: false,
  secret_hint: null,
};

const PROFILE = {
  id: '0190a000-0000-7000-8000-000000000040',
  name: 'Local 768',
  provider_id: OLLAMA.id,
  model_id: 'nomic-embed-text',
  dimensions: 768,
  distance_metric: 'cosine',
  normalize: false,
  max_input_tokens: null,
  status: 'active',
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
};

const chatModel = (providerId: string, modelId: string) => ({
  id: `model-${modelId}`,
  provider_id: providerId,
  model_id: modelId,
  display_name: null,
  kind: 'chat',
  context_window: null,
  max_output_tokens: null,
  enabled: true,
  created_at: '2026-11-18T10:00:00Z',
  updated_at: '2026-11-18T10:00:00Z',
});

const page = (items: unknown[]) => jsonResponse({ items, next_cursor: null, has_more: false });

function renderAt(path: string, session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    ...handlers,
  });
  const store = makeStore();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={store}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { fetchMock, router, store };
}

function bodiesOf(fetchMock: ReturnType<typeof mockApi>, method: string, suffix: string): Promise<unknown>[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(suffix))
    .map((request) => request.json() as Promise<unknown>);
}

describe('AI providers pages', () => {
  it('is hidden from users without providers.read and requests nothing', async () => {
    const { fetchMock } = renderAt('/admin/providers', MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(accountMenuItem('Settings')).toBeNull();
    const paths = fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname);
    expect(paths.some((path) => path.includes('/providers'))).toBe(false);
  });

  it('lists providers with a masked key hint; readers get no create form', async () => {
    renderAt('/admin/providers', PROVIDER_READER, { 'GET /providers': page([PROVIDER, OLLAMA]) });
    const row = (await screen.findByRole('link', { name: 'OpenAI' })).closest('tr');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText('••••1234')).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText('not tested')).toBeInTheDocument();
    expect(screen.getByText('No key')).toBeInTheDocument();
    expect(accountMenuItem('Settings')).toHaveAttribute('href', '/admin');
    expect(screen.queryByRole('button', { name: 'Add provider' })).not.toBeInTheDocument();
  });

  it('sends the key once on create and keeps it out of the store and browser storage', async () => {
    const user = userEvent.setup();
    const { fetchMock, router, store } = renderAt('/admin/providers', PROVIDER_ADMIN, {
      'GET /providers': page([]),
      'POST /providers': jsonResponse(PROVIDER, 201),
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
    });
    await user.type(await screen.findByRole('textbox', { name: /^Name/ }), 'OpenAI');
    await user.type(screen.getByLabelText(/API key/), API_KEY);
    await user.click(screen.getByRole('button', { name: 'Add provider' }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/admin/providers/${PROVIDER.id}`);
    });
    const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/providers'));
    expect(body).toEqual({ name: 'OpenAI', provider_type: 'openai', api_key: API_KEY });
    expect(await screen.findByRole('heading', { name: 'OpenAI' })).toBeInTheDocument();
    expect(JSON.stringify(store.getState())).not.toContain(API_KEY);
    expect(browserStorageDump()).not.toContain(API_KEY);
    expect(document.body.innerHTML).not.toContain(API_KEY);
  });

  it('sets up and tests the standard search profile for the first OpenAI provider', async () => {
    const user = userEvent.setup();
    const created = { ...PROFILE, id: 'standard', name: 'Standard search', provider_id: PROVIDER.id };
    const { fetchMock } = renderAt('/admin/providers', PROVIDER_ADMIN, {
      'GET /providers': page([]),
      'POST /providers': jsonResponse(PROVIDER, 201),
      'GET /embedding-profiles': page([{ ...PROFILE, status: 'retired' }]),
      'POST /embedding-profiles': jsonResponse(created, 201),
      [`POST /providers/${PROVIDER.id}/models`]: jsonResponse(chatModel(PROVIDER.id, 'gpt-5-mini'), 201),
      [`POST /providers/${PROVIDER.id}/test`]: jsonResponse({
        status: 'ok',
        latency_ms: 80,
        tested_at: '2026-11-18T10:00:00Z',
        models: ['gpt-5-mini', 'gpt-5', 'text-embedding-3-small'],
        error: null,
      }),
      'POST /embedding-profiles/standard/test': jsonResponse({
        status: 'ok',
        latency_ms: 120,
        tested_at: '2026-11-18T10:00:00Z',
        expected_dimensions: 1536,
        actual_dimensions: 1536,
        error: null,
      }),
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
    });
    await user.type(await screen.findByRole('textbox', { name: /^Name/ }), 'OpenAI');
    await user.type(screen.getByLabelText(/API key/), API_KEY);
    await user.click(screen.getByRole('button', { name: 'Add provider' }));

    const notice = await screen.findByTestId('standard-profile');
    expect(notice).toHaveTextContent('Document search is ready');
    expect(screen.getByTestId('standard-chat-model')).toHaveTextContent('Chat model is ready');
    const [modelBody] = await Promise.all(bodiesOf(fetchMock, 'POST', '/models'));
    expect(modelBody).toEqual({ model_id: 'gpt-5-mini', display_name: 'GPT-5 mini' });
    expect(notice).toHaveTextContent('“Standard search”');
    const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/embedding-profiles'));
    expect(body).toEqual({
      name: 'Standard search',
      provider_id: PROVIDER.id,
      model_id: 'text-embedding-3-small',
      dimensions: 1536,
      distance_metric: 'cosine',
      normalize: true,
    });
    expect(document.body.innerHTML).not.toContain(API_KEY);
  });

  it('asks to pull the model when Ollama does not have it yet', async () => {
    const user = userEvent.setup();
    const created = { ...PROFILE, id: 'standard', name: 'Standard search', model_id: 'bge-m3' };
    renderAt('/admin/providers', PROVIDER_ADMIN, {
      'GET /providers': page([]),
      'POST /providers': jsonResponse(OLLAMA, 201),
      'GET /embedding-profiles': page([]),
      'POST /embedding-profiles': jsonResponse(created, 201),
      [`POST /providers/${OLLAMA.id}/models`]: jsonResponse(chatModel(OLLAMA.id, 'qwen3:8b'), 201),
      [`POST /providers/${OLLAMA.id}/test`]: jsonResponse({
        status: 'ok',
        latency_ms: 10,
        tested_at: '2026-11-18T10:00:00Z',
        models: ['llama3:8b'],
        error: null,
      }),
      'POST /embedding-profiles/standard/test': jsonResponse({
        status: 'failed',
        latency_ms: 20,
        tested_at: '2026-11-18T10:00:00Z',
        expected_dimensions: 1024,
        actual_dimensions: null,
        error: { code: 'model_not_found', message: 'model "bge-m3" not found' },
      }),
      [`GET /providers/${OLLAMA.id}`]: jsonResponse(OLLAMA),
      [`GET /providers/${OLLAMA.id}/models`]: jsonResponse({ items: [] }),
    });
    await user.type(await screen.findByRole('textbox', { name: /^Name/ }), 'Local');
    await chooseOption(user, screen.getByRole('combobox', { name: /Type/ }), 'ollama');
    await user.type(screen.getByRole('textbox', { name: /Base URL/ }), 'http://ollama:11434');
    await user.click(screen.getByRole('button', { name: 'Add provider' }));

    const notice = await screen.findByTestId('standard-profile');
    expect(notice).toHaveTextContent('download the search model');
    expect(within(notice).getByText('ollama pull bge-m3')).toBeInTheDocument();
    const chat = screen.getByTestId('standard-chat-model');
    expect(chat).toHaveTextContent('Download the chat model');
    expect(within(chat).getByText('ollama pull qwen3:8b')).toBeInTheDocument();
  });

  it('creates no profile when an active one exists or the provider cannot embed', async () => {
    const user = userEvent.setup();
    const claude = { ...PROVIDER, provider_type: 'anthropic', name: 'Claude' };
    const { fetchMock } = renderAt('/admin/providers', PROVIDER_ADMIN, {
      'GET /providers': page([claude]),
      'POST /providers': jsonResponse(PROVIDER, 201),
      'GET /embedding-profiles': page([PROFILE]),
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
    });
    // Only Anthropic so far: say in plain words what search still needs.
    expect(await screen.findByTestId('no-search-provider')).toHaveTextContent('OpenAI key or a local model');
    await user.type(screen.getByRole('textbox', { name: /^Name/ }), 'OpenAI');
    await user.type(screen.getByLabelText(/API key/), API_KEY);
    await user.click(screen.getByRole('button', { name: 'Add provider' }));

    expect(await screen.findByRole('heading', { name: 'OpenAI' })).toBeInTheDocument();
    expect(screen.queryByTestId('standard-profile')).toBeNull();
    expect(bodiesOf(fetchMock, 'POST', '/embedding-profiles')).toHaveLength(0);
  });

  it('does not ask for a search provider once one exists', async () => {
    renderAt('/admin/providers', PROVIDER_READER, { 'GET /providers': page([PROVIDER]) });
    expect(await screen.findByRole('link', { name: 'OpenAI' })).toBeInTheDocument();
    expect(screen.queryByTestId('no-search-provider')).toBeNull();
  });

  it('adds a recommended chat model in one click and marks the ones already added', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(`/admin/providers/${PROVIDER.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [chatModel(PROVIDER.id, 'gpt-5')] }),
      [`POST /providers/${PROVIDER.id}/models`]: jsonResponse(chatModel(PROVIDER.id, 'gpt-5-mini'), 201),
    });
    const quality = await screen.findByTestId('recommended-quality');
    expect(within(quality).getByRole('button', { name: 'Add GPT-5' })).toBeDisabled();
    expect(within(quality).getByText('Added')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Add GPT-5 mini' }));
    const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/models'));
    expect(body).toEqual({ model_id: 'gpt-5-mini', display_name: 'GPT-5 mini' });
  });

  it('has no recommendations for an OpenAI-compatible server', async () => {
    const vllm = { ...PROVIDER, provider_type: 'openai_compatible', name: 'vLLM' };
    renderAt(`/admin/providers/${PROVIDER.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(vllm),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
    });
    expect(await screen.findByRole('heading', { name: 'vLLM' })).toBeInTheDocument();
    expect(screen.queryByTestId('recommended-models')).toBeNull();
  });

  it('shows a network policy refusal under the base URL field', async () => {
    const user = userEvent.setup();
    const { store } = renderAt('/admin/providers', PROVIDER_ADMIN, {
      'GET /providers': page([]),
      'POST /providers': problem(422, 'endpoint_not_allowed', {
        errors: [
          {
            field: 'body.base_url',
            code: 'address_never_allowed',
            message: 'Endpoint is not allowed by instance network policy.',
          },
        ],
      }),
    });
    await user.type(await screen.findByRole('textbox', { name: /^Name/ }), 'Metadata');
    await user.type(screen.getByRole('textbox', { name: /^Base URL/ }), 'https://169.254.169.254');
    await user.type(screen.getByLabelText(/API key/), API_KEY);
    await user.click(screen.getByRole('button', { name: 'Add provider' }));
    expect(
      await screen.findByText('Endpoint is not allowed by instance network policy.'),
    ).toBeInTheDocument();
    expect(screen.getByText(/allowlist in the instance configuration/)).toBeInTheDocument();
    // the key stays in the form for another try, but not in the store
    expect(screen.getByLabelText(/API key/)).toHaveValue(API_KEY);
    expect(JSON.stringify(store.getState())).not.toContain(API_KEY);
  });

  it('tests the connection and shows only the typed error', async () => {
    const user = userEvent.setup();
    renderAt(`/admin/providers/${PROVIDER.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([PROVIDER]),
      [`POST /providers/${PROVIDER.id}/test`]: jsonResponse({
        status: 'failed',
        latency_ms: 120,
        tested_at: '2026-11-18T10:05:00Z',
        models: [],
        error: { code: 'provider_auth_failed', message: 'The provider rejected the credentials.' },
      }),
    });
    await user.click(await screen.findByRole('button', { name: 'Test connection' }));
    const outcome = await screen.findByTestId('test-outcome');
    expect(within(outcome).getByText('Connection failed')).toBeInTheDocument();
    expect(within(outcome).getByText(/The provider rejected the credentials/)).toBeInTheDocument();
    expect(within(outcome).getByText('(provider_auth_failed)')).toBeInTheDocument();
  });

  it('replaces a key with a PATCH that carries only the key, then clears the field', async () => {
    const user = userEvent.setup();
    const { fetchMock, store } = renderAt(`/admin/providers/${PROVIDER.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([PROVIDER]),
      [`PATCH /providers/${PROVIDER.id}`]: jsonResponse({ ...PROVIDER, secret_hint: '••••5678' }),
    });
    await user.type(await screen.findByLabelText('New API key'), API_KEY);
    await user.click(screen.getByRole('button', { name: 'Replace key' }));
    await waitFor(() => {
      expect(screen.getByLabelText('New API key')).toHaveValue('');
    });
    const [body] = await Promise.all(bodiesOf(fetchMock, 'PATCH', `/providers/${PROVIDER.id}`));
    expect(body).toEqual({ api_key: API_KEY });
    expect(JSON.stringify(store.getState())).not.toContain(API_KEY);
    // a cloud provider's key can be replaced but not removed
    expect(screen.queryByRole('button', { name: 'Remove key' })).not.toBeInTheDocument();
  });

  it('removes the key of a local provider with api_key null', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(`/admin/providers/${OLLAMA.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${OLLAMA.id}`]: jsonResponse({ ...OLLAMA, has_secret: true }),
      [`GET /providers/${OLLAMA.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([OLLAMA]),
      [`PATCH /providers/${OLLAMA.id}`]: jsonResponse(OLLAMA),
    });
    await user.click(await screen.findByRole('button', { name: 'Remove key' }));
    await user.click(screen.getByRole('button', { name: 'Remove the key' }));
    await waitFor(async () => {
      const [body] = await Promise.all(bodiesOf(fetchMock, 'PATCH', `/providers/${OLLAMA.id}`));
      expect(body).toEqual({ api_key: null });
    });
  });

  it('explains why a provider in use cannot be deleted', async () => {
    const user = userEvent.setup();
    renderAt(`/admin/providers/${OLLAMA.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${OLLAMA.id}`]: jsonResponse(OLLAMA),
      [`GET /providers/${OLLAMA.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([OLLAMA]),
      [`DELETE /providers/${OLLAMA.id}`]: problem(409, 'provider_in_use'),
    });
    await user.click(await screen.findByRole('button', { name: 'Delete provider' }));
    await user.click(screen.getAllByRole('button', { name: 'Delete provider' })[0]!);
    expect(await screen.findByText(/used by an embedding profile/)).toBeInTheDocument();
  });

  it('adds a chat model', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(`/admin/providers/${PROVIDER.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${PROVIDER.id}`]: jsonResponse(PROVIDER),
      [`GET /providers/${PROVIDER.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([PROVIDER]),
      [`POST /providers/${PROVIDER.id}/models`]: problem(409, 'model_id_taken'),
    });
    await user.type(await screen.findByRole('combobox', { name: 'Model ID' }), 'gpt-x');
    await user.click(screen.getByRole('button', { name: 'Add model' }));
    expect(await screen.findByText('This provider already has a model with this ID.')).toBeInTheDocument();
    const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/models'));
    expect(body).toEqual({ model_id: 'gpt-x', display_name: null });
  });
});

describe('the provider of the local model', () => {
  const LOCAL = {
    ...PROVIDER,
    id: '0190a000-0000-7000-8000-000000000032',
    name: 'BGE-M3 (Local)',
    provider_type: 'local_bge_m3',
    base_url: 'http://embedding-service:8100',
    has_secret: false,
    secret_hint: null,
  };

  it('has no address, key or models to edit and leads to the model itself', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(`/admin/providers/${LOCAL.id}`, PROVIDER_ADMIN, {
      [`GET /providers/${LOCAL.id}`]: jsonResponse(LOCAL),
      [`GET /providers/${LOCAL.id}/models`]: jsonResponse({ items: [] }),
      'GET /providers': page([LOCAL]),
      [`PATCH /providers/${LOCAL.id}`]: jsonResponse({ ...LOCAL, name: 'Our model' }),
    });
    expect(await screen.findByRole('link', { name: 'Embedding models' })).toHaveAttribute(
      'href',
      '/admin/embedding-providers',
    );
    expect(screen.queryByRole('textbox', { name: /Base URL/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/API key/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add model' })).not.toBeInTheDocument();
    const name = screen.getByRole('textbox', { name: /^Name/ });
    await user.clear(name);
    await user.type(name, 'Our model');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(async () => {
      const [body] = await Promise.all(bodiesOf(fetchMock, 'PATCH', LOCAL.id));
      expect(body).toMatchObject({ name: 'Our model' });
      expect(body).not.toHaveProperty('base_url'); // the address is the server's configuration
    });
  });

  it('is not offered among the types to add', async () => {
    const user = userEvent.setup();
    renderAt('/admin/providers', PROVIDER_ADMIN, { 'GET /providers': page([LOCAL]) });
    expect(await screen.findByRole('link', { name: 'BGE-M3 (Local)' })).toBeInTheDocument();
    const labels = await optionLabels(user, await screen.findByRole('combobox', { name: /Type/ }));
    expect(labels.join()).not.toContain('BGE-M3');
  });
});

describe('embedding profiles page', () => {
  const vectors = (overrides: Record<string, unknown> = {}) => ({
    vectors: 1200,
    knowledge_bases: 0,
    running_migrations: 0,
    deletable: true,
    ...overrides,
  });

  it('deletes the stored vectors of an unused profile after a confirmation', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/admin/embedding-profiles', PROVIDER_ADMIN, {
      'GET /embedding-profiles': page([PROFILE]),
      'GET /providers': page([OLLAMA]),
      [`GET /embedding-profiles/${PROFILE.id}/vectors`]: jsonResponse(vectors()),
      [`DELETE /embedding-profiles/${PROFILE.id}/vectors`]: jsonResponse(vectors(), 202),
    });
    await user.click(await screen.findByRole('button', { name: 'Vectors: Local 768' }));
    const row = within(await screen.findByTestId('profile-vectors'));
    expect(row.getByText('Stored vectors: 1,200. Knowledge bases that use them: 0.')).toBeInTheDocument();
    expect(row.getByText(/needs new embeddings/)).toBeInTheDocument();
    await user.click(row.getByRole('button', { name: 'Delete vectors' }));
    expect(bodiesOf(fetchMock, 'DELETE', '/vectors')).toHaveLength(0);
    await user.click(row.getByRole('button', { name: 'Confirm delete' }));
    expect(await row.findByText('Being deleted')).toBeInTheDocument();
  });

  it('does not offer to delete vectors that are in use', async () => {
    const user = userEvent.setup();
    renderAt('/admin/embedding-profiles', PROVIDER_ADMIN, {
      'GET /embedding-profiles': page([PROFILE]),
      'GET /providers': page([OLLAMA]),
      [`GET /embedding-profiles/${PROFILE.id}/vectors`]: jsonResponse(
        vectors({ knowledge_bases: 2, deletable: false }),
      ),
    });
    await user.click(await screen.findByRole('button', { name: 'Vectors: Local 768' }));
    const row = within(await screen.findByTestId('profile-vectors'));
    expect(row.getByText(/Knowledge bases that use them: 2/)).toBeInTheDocument();
    expect(row.queryByRole('button')).not.toBeInTheDocument();
  });

  it.each([
    ['openai', 'Cheapest', 'text-embedding-3-small', 1536],
    ['openai', 'Best value', 'text-embedding-3-small', 1536],
    ['openai', 'Best quality', 'text-embedding-3-large', 3072],
    ['ollama', 'Cheapest', 'nomic-embed-text', 768],
    ['ollama', 'Best value', 'bge-m3', 1024],
    ['ollama', 'Best quality', 'qwen3-embedding:4b', 2560],
  ])(
    'creates a %s profile from the "%s" preset without typing anything',
    async (type, tier, model, dimensions) => {
      const user = userEvent.setup();
      const provider = type === 'ollama' ? OLLAMA : PROVIDER;
      const { fetchMock } = renderAt('/admin/embedding-profiles', PROVIDER_ADMIN, {
        'GET /embedding-profiles': page([]),
        'GET /providers': page([provider]),
        'POST /embedding-profiles': jsonResponse(PROFILE, 201),
      });
      // "Best value" is chosen from the start.
      expect(await screen.findByRole('radio', { name: 'Best value' })).toBeChecked();
      await user.click(screen.getByRole('radio', { name: tier }));
      expect(screen.getByTestId('preset-summary')).toHaveTextContent(model);
      expect(screen.queryByRole('spinbutton', { name: /^Dimensions/ })).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Add profile' }));
      await waitFor(async () => {
        const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/embedding-profiles'));
        expect(body).toEqual({
          name: `${provider.name} · ${model}`,
          provider_id: provider.id,
          model_id: model,
          dimensions,
          distance_metric: 'cosine',
          normalize: true,
        });
      });
    },
  );

  it('offers no presets for an OpenAI-compatible server', async () => {
    renderAt('/admin/embedding-profiles', PROVIDER_ADMIN, {
      'GET /embedding-profiles': page([]),
      'GET /providers': page([{ ...PROVIDER, provider_type: 'openai_compatible', name: 'vLLM' }]),
    });
    expect(await screen.findByText(/can run any model: enter it yourself/)).toBeInTheDocument();
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: /^Model ID/ })).toBeInTheDocument();
  });

  it('creates a profile on an embedding-capable provider and tests its dimension', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/admin/embedding-profiles', PROVIDER_ADMIN, {
      'GET /embedding-profiles': page([PROFILE]),
      'GET /providers': page([{ ...PROVIDER, provider_type: 'anthropic', name: 'Claude' }, OLLAMA]),
      'POST /embedding-profiles': jsonResponse(PROFILE, 201),
      [`POST /embedding-profiles/${PROFILE.id}/test`]: jsonResponse({
        status: 'failed',
        latency_ms: 30,
        tested_at: '2026-11-18T10:05:00Z',
        expected_dimensions: 768,
        actual_dimensions: 1024,
        error: { code: 'dimension_mismatch', message: 'The model returned vectors of another size.' },
      }),
    });
    const providerSelect = await screen.findByRole('combobox', { name: /^Provider/ });
    // Anthropic has no embeddings API: not offered
    expect(within(providerSelect).queryByRole('option', { name: 'Claude' })).not.toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: /^Name/ }), 'Local 768');
    // Custom settings: the preset's values stay in the fields to edit.
    await user.click(screen.getByRole('radio', { name: 'Custom settings' }));
    expect(screen.getByRole('textbox', { name: /^Model ID/ })).toHaveValue('bge-m3');
    await user.clear(screen.getByRole('textbox', { name: /^Model ID/ }));
    await user.type(screen.getByRole('textbox', { name: /^Model ID/ }), 'nomic-embed-text');
    await user.clear(screen.getByRole('spinbutton', { name: /^Dimensions/ }));
    await user.type(screen.getByRole('spinbutton', { name: /^Dimensions/ }), '768');
    await user.click(screen.getByRole('checkbox', { name: 'Normalize vectors' }));
    await user.click(screen.getByRole('button', { name: 'Add profile' }));
    await waitFor(async () => {
      const [body] = await Promise.all(bodiesOf(fetchMock, 'POST', '/embedding-profiles'));
      expect(body).toEqual({
        name: 'Local 768',
        provider_id: OLLAMA.id,
        model_id: 'nomic-embed-text',
        dimensions: 768,
        distance_metric: 'cosine',
        normalize: false,
      });
    });

    await user.click(screen.getByRole('button', { name: 'Test' }));
    const outcome = await screen.findByTestId('test-outcome');
    expect(within(outcome).getByText('Expected 768, got 1024.')).toBeInTheDocument();
    expect(within(outcome).getByText('(dimension_mismatch)')).toBeInTheDocument();
  });
});

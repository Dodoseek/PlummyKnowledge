import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import {
  ADMIN_SESSION,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
} from '../../test/utils';
import type { LocalModel } from './localModelApi';

const PATH = '/settings/embedding-providers';
const MODEL_PATH = `${PATH}/bge-m3`;
const ADMIN = {
  ...ADMIN_SESSION,
  permissions: [...ADMIN_SESSION.permissions, 'providers.read', 'providers.manage'],
};
const READER = { ...MEMBER_SESSION, permissions: ['chat.use', 'providers.read'] };

const MODEL: LocalModel = {
  name: 'BGE-M3 (Local)',
  description: 'Multilingual local embedding model',
  repository: 'BAAI/bge-m3',
  revision: '5617a9f61b028005a4858fdac845db406aefb181',
  license: 'MIT',
  languages: '100+',
  dimensions: 1024,
  max_sequence_length: 8192,
  installation_status: 'not_downloaded',
  stage: null,
  downloaded_bytes: 0,
  download_size: 2_284_696_739,
  progress_percent: 0,
  disk_usage: null,
  installed_at: null,
  error: null,
  service_available: true,
  runtime_status: 'unloaded',
  runtime_error: null,
  is_loaded: false,
  device: null,
  memory_usage: null,
  last_used_at: null,
  active_requests: 0,
  queued_requests: 0,
  is_active: false,
  is_default: false,
  knowledge_bases: 0,
  migrating: false,
  embedding_profile_id: null,
  batch_size: 8,
  max_tokens: 1024,
  auto_unload_timeout: 600,
  auto_unload_managed: false,
};
const INSTALLED: Partial<LocalModel> = {
  installation_status: 'installed',
  downloaded_bytes: MODEL.download_size,
  progress_percent: 100,
  disk_usage: MODEL.download_size,
  installed_at: '2026-12-20T10:00:00Z',
};
const LOADED: Partial<LocalModel> = {
  ...INSTALLED,
  runtime_status: 'ready',
  is_loaded: true,
  device: 'cpu',
  memory_usage: 1_600_000_000,
  last_used_at: '2026-12-20T11:00:00Z',
};
const OPENAI = {
  embedding_profile_id: '0190a000-0000-7000-8000-000000000040',
  name: 'Standard search',
  provider_id: '0190a000-0000-7000-8000-000000000030',
  provider_name: 'OpenAI',
  provider_type: 'openai',
  provider_enabled: true,
  model_id: 'text-embedding-3-small',
  dimensions: 1536,
  is_default: false,
  knowledge_bases: 3,
};

const answer = (model: Partial<LocalModel> = {}, items: unknown[] = [OPENAI]) =>
  jsonResponse({ items, default_embedding_profile_id: null, bge_m3: { ...MODEL, ...model } });

function renderPage(session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    ...handlers,
  });
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/embedding-providers'] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return fetchMock;
}

function requests(fetchMock: ReturnType<typeof mockApi>, method: string, path: string): Request[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(path));
}

const card = async () => within(await screen.findByTestId('local-model'));

describe('embedding models page', () => {
  it('is closed without providers.read and requests nothing', async () => {
    const fetchMock = renderPage(MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(requests(fetchMock, 'GET', PATH)).toHaveLength(0);
  });

  it('shows a reader the state without any action', async () => {
    renderPage(READER, { [`GET ${PATH}`]: answer(LOADED) });
    const model = await card();
    expect(model.getByText('Installed')).toBeInTheDocument();
    expect(model.getByText('Ready')).toBeInTheDocument();
    expect(model.queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Use for new ones/ })).not.toBeInTheDocument();
  });

  it('chooses the model of new knowledge bases and says that existing ones keep theirs', async () => {
    const user = userEvent.setup();
    let chosen = false;
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: () => answer({}, [{ ...OPENAI, is_default: chosen }]),
      [`PUT ${PATH}/active`]: () => {
        chosen = true;
        return answer({}, [{ ...OPENAI, is_default: true }]);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Use for new ones: Standard search' }));
    expect(await screen.findByText('For new ones')).toBeInTheDocument();
    expect(screen.getByText(/all its documents then get new vectors/)).toBeInTheDocument();
    const [request] = requests(fetchMock, 'PUT', '/active');
    expect(await request?.json()).toEqual({ embedding_profile_id: OPENAI.embedding_profile_id });
  });

  it('reports that the list cannot be loaded', async () => {
    renderPage(ADMIN, { [`GET ${PATH}`]: problem(503, 'service_unavailable') });
    expect(await screen.findByText('Cannot load profiles')).toBeInTheDocument();
    expect(screen.queryByTestId('local-model')).not.toBeInTheDocument();
  });
});

describe('local BGE-M3', () => {
  it('is not installed at first: facts, requirements and nothing but the download', async () => {
    renderPage(ADMIN, { [`GET ${PATH}`]: answer() });
    const model = await card();
    expect(model.getByRole('heading', { name: 'BGE-M3 (Local)' })).toBeInTheDocument();
    expect(model.getByText(/1024 dimensions · 100\+ languages · MIT license/)).toBeInTheDocument();
    expect(model.getByText('Not installed')).toBeInTheDocument();
    expect(model.getByText(/2–3 GB of memory/)).toBeInTheDocument();
    expect(model.getByTestId('local-model-active')).toHaveTextContent('Not active');
    expect(model.getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Download and install',
    ]);
  });

  it('downloads only after the click, follows the progress and then offers the installed model', async () => {
    const user = userEvent.setup();
    const states: Partial<LocalModel>[] = [
      { installation_status: 'downloading', downloaded_bytes: 571_174_184, progress_percent: 25 },
      { installation_status: 'verifying', downloaded_bytes: MODEL.download_size, progress_percent: 100 },
      INSTALLED,
    ];
    let started = false;
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: () => answer(started ? (states.length > 1 ? states.shift() : states[0]) : {}),
      [`POST ${MODEL_PATH}/download`]: () => {
        started = true;
        return jsonResponse({ ...MODEL, installation_status: 'downloading' }, 202);
      },
    });
    const button = await screen.findByRole('button', { name: 'Download and install' });
    expect(requests(fetchMock, 'POST', '/download')).toHaveLength(0);
    await user.click(button);

    const model = await card();
    expect(await model.findByText('Downloading')).toBeInTheDocument();
    expect(model.getByRole('progressbar', { name: 'Downloading' })).toHaveAttribute('aria-valuenow', '25');
    expect(model.getByText(/25%/)).toBeInTheDocument();
    expect(model.queryByRole('button', { name: 'Use for new ones' })).not.toBeInTheDocument();
    // Not offered while it is being checked either.
    expect(await model.findByText('Being checked', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(model.queryByRole('button', { name: 'Use for new ones' })).not.toBeInTheDocument();
    expect(await model.findByText('Installed', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(model.getByText('Not loaded')).toBeInTheDocument();
    expect(model.getByRole('button', { name: 'Use for new ones' })).toBeEnabled();
    expect(requests(fetchMock, 'POST', '/download')).toHaveLength(1);
  });

  it('cancels a download', async () => {
    const user = userEvent.setup();
    let cancelled = false;
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: () =>
        answer(cancelled ? {} : { installation_status: 'downloading', progress_percent: 40 }),
      [`POST ${MODEL_PATH}/download/cancel`]: () => {
        cancelled = true;
        return jsonResponse(MODEL, 202);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(await screen.findByRole('button', { name: 'Download and install' })).toBeInTheDocument();
    expect(requests(fetchMock, 'POST', '/download/cancel')).toHaveLength(1);
  });

  it.each([
    ['insufficient_disk_space', 'Not enough free space on the disk.'],
    ['checksum_mismatch', /damaged and were removed/],
    ['something_new', 'Error code: something_new.'],
  ])('explains the installation error %s and lets try again', async (code, text) => {
    renderPage(ADMIN, { [`GET ${PATH}`]: answer({ installation_status: 'error', error: code }) });
    const model = await card();
    expect(model.getAllByText('Installation error').length).toBeGreaterThan(0);
    expect(model.getByText(text)).toBeInTheDocument();
    expect(model.getByRole('button', { name: 'Download and install' })).toBeEnabled();
  });

  it('shows how to start the service when it is not running', async () => {
    renderPage(ADMIN, { [`GET ${PATH}`]: answer({ service_available: false, runtime_status: null }) });
    const notice = within(await screen.findByTestId('local-model-service-off'));
    expect(notice.getByText('--profile local-embeddings')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download and install' })).toBeDisabled();
  });

  it('is activated and deactivated, which does not depend on the memory', async () => {
    const user = userEvent.setup();
    let active = false;
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: () => answer({ ...INSTALLED, is_active: active, is_default: active }),
      [`PUT ${PATH}/active`]: () => {
        active = !active;
        return answer({ ...INSTALLED, is_active: active, is_default: active });
      },
    });
    const model = await card();
    await user.click(await model.findByRole('button', { name: 'Use for new ones' }));
    await waitFor(() => {
      expect(model.getByTestId('local-model-active')).toHaveTextContent(/^Active$/);
    });
    expect(model.getByText('Not loaded')).toBeInTheDocument(); // active, yet not in the memory
    await user.click(model.getByRole('button', { name: 'Do not use for new ones' }));
    await waitFor(() => {
      expect(model.getByTestId('local-model-active')).toHaveTextContent('Not active');
    });
    const bodies = await Promise.all(requests(fetchMock, 'PUT', '/active').map((item) => item.json()));
    expect(bodies).toEqual([{ provider: 'bge-m3' }, { embedding_profile_id: null }]);
  });

  it('is loaded and unloaded without a confirmation and shows the measured memory', async () => {
    const user = userEvent.setup();
    let state = INSTALLED;
    renderPage(ADMIN, {
      [`GET ${PATH}`]: () => answer(state),
      [`POST ${MODEL_PATH}/load`]: () => {
        state = LOADED;
        return jsonResponse({ ...MODEL, ...LOADED }, 202);
      },
      [`POST ${MODEL_PATH}/unload`]: () => {
        state = INSTALLED;
        return jsonResponse({ ...MODEL, ...INSTALLED });
      },
    });
    const model = await card();
    expect(model.queryByText(/Memory used/)).not.toBeInTheDocument();
    await user.click(model.getByRole('button', { name: 'Load into memory' }));
    expect(await model.findByText('Ready')).toBeInTheDocument();
    expect(model.getByText(/^Memory used: 1\.\d GB$/)).toBeInTheDocument();
    await user.click(model.getByRole('button', { name: 'Unload from memory' }));
    expect(await model.findByText('Not loaded')).toBeInTheDocument();
    expect(model.getByText('Installed')).toBeInTheDocument(); // the files stay
  });

  it('says why it cannot be unloaded now', async () => {
    const user = userEvent.setup();
    renderPage(ADMIN, {
      [`GET ${PATH}`]: answer({ ...LOADED, active_requests: 2 }),
      [`POST ${MODEL_PATH}/unload`]: problem(409, 'local_model_busy'),
    });
    await user.click(await screen.findByRole('button', { name: 'Unload from memory' }));
    expect(await screen.findByText(/working on requests/)).toBeInTheDocument();
  });

  it('shows a failure to load into the memory', async () => {
    renderPage(ADMIN, {
      [`GET ${PATH}`]: answer({ ...INSTALLED, runtime_status: 'error', runtime_error: 'out_of_memory' }),
    });
    const model = await card();
    expect(model.getByText(/Raise the memory limit/)).toBeInTheDocument();
    expect(model.getByRole('button', { name: 'Load into memory' })).toBeEnabled();
  });

  it.each([
    [
      { status: 'ok', latency_ms: 1240, dimensions: 1024, error: null },
      /a vector of 1024 dimensions in 1\.2 s/,
    ],
    [
      { status: 'failed', latency_ms: 90, dimensions: null, error: 'model_files_invalid' },
      /Delete the model and download it again/,
    ],
  ])('checks the model: %o', async (result, text) => {
    const user = userEvent.setup();
    renderPage(ADMIN, {
      [`GET ${PATH}`]: answer(INSTALLED),
      [`POST ${MODEL_PATH}/test`]: jsonResponse(result),
    });
    await user.click(await screen.findByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('local-model-test')).toHaveTextContent(text);
  });

  it('deletes the files only after a confirmation', async () => {
    const user = userEvent.setup();
    let deleted = false;
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: () => answer(deleted ? {} : INSTALLED),
      [`DELETE ${MODEL_PATH}`]: () => {
        deleted = true;
        return jsonResponse({ ...MODEL, installation_status: 'deleting' }, 202);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Delete from the disk' }));
    let dialog = within(await screen.findByRole('alertdialog'));
    expect(dialog.getByText(/Documents, vectors and settings stay/)).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });
    expect(requests(fetchMock, 'DELETE', MODEL_PATH)).toHaveLength(0);

    await user.click(screen.getByRole('button', { name: 'Delete from the disk' }));
    dialog = within(await screen.findByRole('alertdialog'));
    await user.click(dialog.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByRole('button', { name: 'Download and install' })).toBeInTheDocument();
    expect(requests(fetchMock, 'DELETE', MODEL_PATH)).toHaveLength(1);
  });

  it('cannot be deleted while it is active and says what to do first', async () => {
    renderPage(ADMIN, { [`GET ${PATH}`]: answer({ ...INSTALLED, is_active: true, knowledge_bases: 1 }) });
    expect(await screen.findByRole('button', { name: 'Delete from the disk' })).toBeDisabled();
    expect(screen.getByText(/choose another model for new knowledge bases/)).toBeInTheDocument();
  });

  it('saves the settings and turns automatic unloading off with a zero', async () => {
    const user = userEvent.setup();
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: answer(INSTALLED),
      [`PATCH ${MODEL_PATH}/settings`]: jsonResponse({ ...MODEL, ...INSTALLED }),
    });
    const form = within(await screen.findByRole('form', { name: 'Settings' }));
    expect(form.getByRole('spinbutton', { name: 'After this many minutes' })).toHaveValue('10');
    const batch = form.getByRole('spinbutton', { name: 'Texts in one batch' });
    await user.clear(batch);
    await user.type(batch, '4');
    await user.click(form.getByRole('button', { name: 'Save' }));
    expect(await form.findByText('Saved.')).toBeInTheDocument();
    await user.click(form.getByRole('checkbox', { name: 'Unload from memory when idle' }));
    expect(form.queryByRole('spinbutton', { name: 'After this many minutes' })).not.toBeInTheDocument();
    await user.click(form.getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      expect(requests(fetchMock, 'PATCH', '/settings')).toHaveLength(2);
    });
    const bodies = await Promise.all(requests(fetchMock, 'PATCH', '/settings').map((item) => item.json()));
    expect(bodies).toEqual([
      { batch_size: 4, max_tokens: 1024, auto_unload_timeout: 600 },
      { batch_size: 4, max_tokens: 1024, auto_unload_timeout: 0 },
    ]);
  });

  it('does not send a timeout that the server configuration sets, and shows field errors', async () => {
    const user = userEvent.setup();
    const fetchMock = renderPage(ADMIN, {
      [`GET ${PATH}`]: answer({ ...INSTALLED, auto_unload_managed: true }),
      [`PATCH ${MODEL_PATH}/settings`]: problem(422, 'validation_error', {
        errors: [{ field: 'body.max_tokens', code: 'out_of_range', message: 'x' }],
      }),
    });
    const form = within(await screen.findByRole('form', { name: 'Settings' }));
    expect(form.getByText('Set on the server by MODEL_AUTO_UNLOAD_TIMEOUT.')).toBeInTheDocument();
    expect(form.getByRole('checkbox', { name: 'Unload from memory when idle' })).toBeDisabled();
    await user.click(form.getByRole('button', { name: 'Save' }));
    expect(await form.findByText('The value is outside the allowed range.')).toBeInTheDocument();
    const [request] = requests(fetchMock, 'PATCH', '/settings');
    expect(await request?.json()).toEqual({ batch_size: 8, max_tokens: 1024 });
  });
});

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { INITIALIZED, jsonResponse, mockApi, problem, requestOf, SESSION } from '../../test/utils';
import type { UpdateStatus } from './updatesApi';

const ADMIN = { ...SESSION, permissions: ['chat.use', 'jobs.read', 'system.settings.read'] };
const NO_SETTINGS = { ...SESSION, permissions: ['chat.use', 'jobs.read'] };

const status = (overrides: Partial<UpdateStatus> = {}): UpdateStatus => ({
  current_version: '1.1.0',
  check_enabled: true,
  checked_at: '2026-12-07T10:00:00Z',
  latest: {
    version: '1.2.0',
    published_at: '2026-12-06T10:00:00Z',
    release_url: 'https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v1.2.0',
  },
  update_available: true,
  major_upgrade: false,
  last_error: null,
  ...overrides,
});

function renderAt(path: string, session: unknown, updates?: Response) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /health/ready': jsonResponse({ status: 'ready' }),
    ...(updates ? { 'GET /system/updates': updates } : {}),
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return fetchMock;
}

const requested = (fetchMock: ReturnType<typeof mockApi>) =>
  fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname);

afterEach(() => {
  window.localStorage.clear();
});

describe('release notice', () => {
  it('shows a newer version with links to its notes and the upgrade guide', async () => {
    renderAt('/admin', ADMIN, jsonResponse(status()));
    const banner = await screen.findByTestId('update-banner');
    expect(banner).toHaveTextContent('Version 1.2.0 is available');
    const notes = within(banner).getByRole('link', { name: 'Release notes' });
    expect(notes).toHaveAttribute('href', 'https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v1.2.0');
    expect(notes).toHaveAttribute('rel', 'noopener noreferrer');
    expect(within(banner).getByRole('link', { name: 'How to upgrade' })).toHaveAttribute(
      'href',
      'https://github.com/Dodoseek/PlummyKnowledge/blob/main/docs/guides/upgrade.md',
    );
    const card = screen.getByTestId('update-status');
    expect(within(card).getByTestId('installed-version')).toHaveTextContent('1.1.0');
    expect(within(card).getByText('Update')).toBeInTheDocument();
  });

  it('warns about a major version', async () => {
    renderAt(
      '/admin',
      ADMIN,
      jsonResponse(
        status({
          major_upgrade: true,
          latest: {
            version: '2.0.0',
            published_at: null,
            release_url: 'https://github.com/x/releases/tag/v2.0.0',
          },
        }),
      ),
    );
    expect(await screen.findByTestId('update-banner')).toHaveTextContent('new major version');
  });

  it('stays hidden after it is closed for that version', async () => {
    renderAt('/admin', ADMIN, jsonResponse(status()));
    fireEvent.click(await screen.findByRole('button', { name: 'Hide until the next version' }));
    expect(screen.queryByTestId('update-banner')).toBeNull();
    expect(window.localStorage.getItem('plummy.ui.updateDismissed')).toBe('1.2.0');
  });

  it('comes back for a newer version than the dismissed one', async () => {
    window.localStorage.setItem('plummy.ui.updateDismissed', '1.1.5');
    renderAt('/admin', ADMIN, jsonResponse(status()));
    expect(await screen.findByTestId('update-banner')).toBeInTheDocument();
  });

  it('says how to turn the check on when it is off, without a banner', async () => {
    renderAt(
      '/admin',
      ADMIN,
      jsonResponse(status({ check_enabled: false, checked_at: null, latest: null, update_available: false })),
    );
    expect(await screen.findByTestId('update-check-off')).toHaveTextContent('UPDATE_CHECK_ENABLED=true');
    expect(screen.queryByTestId('update-banner')).toBeNull();
    expect(screen.queryByTestId('update-dot')).toBeNull();
  });

  it('reports an up-to-date installation and the reason of a failed check', async () => {
    renderAt(
      '/admin',
      ADMIN,
      jsonResponse(
        status({
          current_version: '1.2.0',
          update_available: false,
          last_error: 'rate_limited',
        }),
      ),
    );
    const card = await screen.findByTestId('update-status');
    await waitFor(() => expect(within(card).getByText('Up to date')).toBeInTheDocument());
    expect(within(card).getByTestId('update-error')).toHaveTextContent("GitHub's request limit");
    expect(screen.queryByTestId('update-banner')).toBeNull();
  });

  it('marks the account menu when a newer version exists', async () => {
    renderAt('/chat', ADMIN, jsonResponse(status()));
    expect((await screen.findAllByTestId('update-dot')).length).toBeGreaterThan(0);
  });

  it('is never requested without the settings permission', async () => {
    const fetchMock = renderAt('/admin', NO_SETTINGS);
    expect(await screen.findByTestId('admin-category-system')).toBeInTheDocument();
    expect(requested(fetchMock)).not.toContain('/api/v1/system/updates');
    expect(screen.queryByTestId('update-status')).toBeNull();
  });

  it('shows nothing when the status cannot be read', async () => {
    renderAt('/admin', ADMIN, problem(403, 'permission_denied'));
    expect(await screen.findByTestId('admin-category-system')).toBeInTheDocument();
    expect(screen.queryByTestId('update-banner')).toBeNull();
    expect(screen.queryByTestId('update-status')).toBeNull();
  });
});

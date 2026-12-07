import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { AppLayout } from '../layouts/AppLayout';
import { RouteErrorPage } from '../pages/RouteErrorPage';
import {
  INITIALIZED,
  jsonResponse,
  mockApi,
  problem,
  requestOf,
  SESSION,
  UNINITIALIZED,
  browserStorageDump,
} from '../test/utils';
import { AppProviders } from './providers/AppProviders';
import { routes } from './routes';
import { makeStore } from './store/store';

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={makeStore()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return router;
}

describe('routes', () => {
  it('opens the chat right after sign-in', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse(SESSION),
      'GET /assistants': jsonResponse({ items: [], next_cursor: null, has_more: false }),
    });
    const router = renderAt('/');
    expect(await screen.findByTestId('no-assistants')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/chat');
    expect(screen.getByTestId('current-user')).toHaveTextContent('First Admin');
    expect(screen.getByTestId('app-version').textContent).toMatch(/^v\d+\.\d+\.\d+/);
    expect(screen.getByTestId('repository-link')).toHaveAttribute(
      'href',
      'https://github.com/Dodoseek/PlummyKnowledge',
    );
  });

  it('opens the documents for a user who cannot chat', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: [] }),
      'GET /knowledge-bases': jsonResponse({ items: [], next_cursor: null, has_more: false }),
    });
    const router = renderAt('/');
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/knowledge-bases');
    });
    expect(screen.queryByRole('link', { name: 'Back to chat' })).toBeNull();
  });

  it('shows the system status on the administration page', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['chat.use', 'jobs.read'] }),
      'GET /health/ready': jsonResponse({ status: 'ready' }),
    });
    renderAt('/admin');
    expect(await screen.findByRole('heading', { name: 'System status' })).toBeInTheDocument();
    expect(await screen.findByTestId('readiness-status')).toHaveTextContent('Ready');
    // Only the sections the session may open are linked.
    expect(screen.getByRole('link', { name: 'Jobs' })).toHaveAttribute('href', '/admin/jobs');
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Back to chat' })).toHaveAttribute('href', '/chat');
    expect(screen.queryByTestId('advanced-sections')).toBeNull();
  });

  it('names the page Settings and links knowledge bases with their permission', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['chat.use', 'knowledge_bases.manage'] }),
      'GET /health/ready': jsonResponse({ status: 'ready' }),
    });
    renderAt('/admin');
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Knowledge bases' })).toHaveAttribute('href', '/knowledge-bases');
  });

  it('hides the knowledge bases card without the permission', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['chat.use', 'jobs.read'] }),
      'GET /health/ready': jsonResponse({ status: 'ready' }),
    });
    renderAt('/admin');
    expect(await screen.findByRole('link', { name: 'Jobs' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Knowledge bases' })).toBeNull();
  });

  it('lists embedding profiles apart, under advanced settings', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['chat.use', 'providers.read'] }),
      'GET /health/ready': jsonResponse({ status: 'ready' }),
    });
    renderAt('/admin');
    const advanced = await screen.findByTestId('advanced-sections');
    expect(within(advanced).getByRole('heading', { name: 'Advanced settings' })).toBeInTheDocument();
    expect(within(advanced).getByRole('link', { name: 'Embedding profiles' })).toHaveAttribute(
      'href',
      '/admin/embedding-profiles',
    );
    expect(within(advanced).queryByRole('link', { name: 'AI providers' })).toBeNull();
    expect(screen.getByRole('link', { name: 'AI providers' })).toHaveAttribute('href', '/admin/providers');
  });

  it.each([
    ['/admin/jobs', ['jobs.read'], 'Settings', '/admin'],
    ['/admin/users', ['users.read'], 'Settings', '/admin'],
    ['/admin/users/u-1', ['users.read'], 'All users', '/admin/users'],
    ['/knowledge-bases/kb-1', [], 'Knowledge bases', '/knowledge-bases'],
  ])('leads one level up from %s, not to the chat', async (path, permissions, name, href) => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['chat.use', ...permissions] }),
    });
    renderAt(path);
    const back = await screen.findByTestId('back-link');
    expect(back).toHaveTextContent(name);
    expect(back).toHaveAttribute('href', href);
    expect(screen.queryByRole('link', { name: 'Back to chat' })).toBeNull();
  });

  it('leads from an administration section to the administration even without the chat', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': jsonResponse({ ...SESSION, permissions: ['jobs.read'] }),
    });
    renderAt('/admin/jobs');
    expect(await screen.findByTestId('back-link')).toHaveAttribute('href', '/admin');
  });

  it('sends an anonymous user to the login page and keeps the target', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': problem(401, 'unauthenticated'),
    });
    const router = renderAt('/?tab=1');
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent('/?tab=1')}`);
    expect(screen.queryByRole('heading', { name: 'System status' })).not.toBeInTheDocument();
    // The sign-in page credits the project too, under the version.
    const repository = screen.getByRole('link', { name: 'Source code on GitHub' });
    expect(repository).toHaveAttribute('href', 'https://github.com/Dodoseek/PlummyKnowledge');
    expect(repository).toHaveAttribute('target', '_blank');
  });

  it('sends everyone to setup while the instance is not initialized', async () => {
    const fetchMock = mockApi({ 'GET /setup/status': jsonResponse(UNINITIALIZED) });
    const router = renderAt('/');
    expect(await screen.findByRole('heading', { name: 'Initial setup' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/setup');
    // No session probe before setup.
    expect(fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname)).not.toContain(
      '/api/v1/auth/me',
    );
  });

  it('redirects from setup to login once the instance is initialized', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': problem(401, 'unauthenticated'),
    });
    const router = renderAt('/setup');
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('shows a retryable error when the backend is unreachable', async () => {
    mockApi({ 'GET /setup/status': new TypeError('Failed to fetch') });
    renderAt('/');
    expect(await screen.findByText('Cannot load the application state')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('signs out with the CSRF token and forgets the session', async () => {
    let signedIn = true;
    const fetchMock = mockApi({
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': () => (signedIn ? jsonResponse(SESSION) : problem(401, 'unauthenticated')),
      'GET /assistants': jsonResponse({ items: [], next_cursor: null, has_more: false }),
      'POST /auth/logout': () => {
        signedIn = false;
        return new Response(null, { status: 204 });
      },
    });
    const router = renderAt('/chat');
    await userEvent.click(await screen.findByTestId('current-user'));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Sign out' }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/login');
    });
    const logout = fetchMock.mock.calls.map(requestOf).find((request) => request.method === 'POST');
    expect(logout?.headers.get('X-CSRF-Token')).toBe(SESSION.csrf_token);
    expect(screen.queryByTestId('current-user')).not.toBeInTheDocument();
    expect(browserStorageDump()).not.toContain(SESSION.csrf_token);
  });

  it('renders the not-found page for unknown routes', () => {
    renderAt('/does/not/exist');
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to home page' })).toHaveAttribute('href', '/');
  });

  it('renders a generic error page without leaking error details', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const Boom = () => {
      throw new Error('secret internal detail');
    };
    const router = createMemoryRouter(
      [
        {
          path: '/',
          element: <AppLayout />,
          errorElement: <RouteErrorPage />,
          children: [{ index: true, element: <Boom /> }],
        },
      ],
      { initialEntries: ['/'] },
    );
    render(
      <AppProviders store={makeStore()}>
        <RouterProvider router={router} />
      </AppProviders>,
    );
    expect(screen.getByRole('heading', { name: 'Something went wrong' })).toBeInTheDocument();
    expect(screen.queryByText(/secret internal detail/)).not.toBeInTheDocument();
    expect(consoleError).toHaveBeenCalled();
  });
});

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { CSRF_HEADER } from '../../shared/api/baseApi';
import {
  accountMenuItem,
  ADMIN_SESSION,
  browserStorageDump,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
} from '../../test/utils';

const ROLES = {
  items: [
    { key: 'admin', name: 'Administrator', description: 'Everything', is_system: true, permissions: [] },
    { key: 'member', name: 'Member', description: 'Chat', is_system: true, permissions: ['chat.use'] },
    { key: 'auditor', name: 'Auditor', description: 'Audit', is_system: true, permissions: [] },
  ],
};

const USER = {
  id: '0190a000-0000-7000-8000-000000000010',
  email: 'new@example.com',
  display_name: 'New User',
  status: 'invited',
  roles: ['member'],
  created_at: '2026-11-18T10:00:00Z',
  last_login_at: null,
  has_password: false,
  groups: [],
};

const IDENTITY = {
  id: '0190a000-0000-7000-8000-000000000030',
  issuer: 'https://idp.example.test/realms/corp',
  email: 'new@example.com',
  created_at: '2026-11-18T10:00:00Z',
  last_login_at: '2026-11-18T11:00:00Z',
};

const GROUP = {
  id: '0190a000-0000-7000-8000-000000000020',
  name: 'Engineering',
  description: null,
  member_count: 0,
  created_at: '2026-11-18T10:00:00Z',
  members: [],
  roles: ['member'],
};

const ACTIVATION_TOKEN = 'one-time-activation-token-value';

function renderAt(path: string, session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /roles': jsonResponse(ROLES),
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

const page = (items: unknown[], next: string | null = null) =>
  jsonResponse({ items, next_cursor: next, has_more: next !== null });

describe('administration pages', () => {
  it('hides admin links and pages from a member without requesting admin data', async () => {
    const { fetchMock } = renderAt('/admin/users', MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(accountMenuItem('Administration')).toBeNull();
    const paths = fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname);
    expect(paths.some((path) => path.endsWith('/users'))).toBe(false);
  });

  it('lists users and pages with the cursor, sending only allowlisted parameters', async () => {
    const { fetchMock } = renderAt('/admin/users', ADMIN_SESSION, {
      'GET /users': (_init, request) =>
        new URL(request.url).searchParams.has('cursor')
          ? page([{ ...USER, id: 'second', email: 'second@example.com', display_name: 'Second' }])
          : page([USER], 'cursor-1'),
    });
    expect(await screen.findByRole('link', { name: 'New User' })).toBeInTheDocument();
    expect(accountMenuItem('Administration')).toHaveAttribute('href', '/admin');

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));

    expect(await screen.findByRole('link', { name: 'Second' })).toBeInTheDocument();
    const urls = fetchMock.mock.calls
      .map(requestOf)
      .filter((request) => new URL(request.url).pathname.endsWith('/users'))
      .map((request) => new URL(request.url).searchParams);
    expect([...urls[0]!.keys()]).toEqual(['limit']);
    expect(urls.at(-1)!.get('cursor')).toBe('cursor-1');
  });

  it('invites a user and shows the activation link once, without storing it', async () => {
    const { fetchMock } = renderAt('/admin/users', ADMIN_SESSION, {
      'GET /users': page([]),
      'POST /users': jsonResponse(
        {
          user: USER,
          activation: {
            url: `https://kb.example.test/activate#token=${ACTIVATION_TOKEN}`,
            expires_at: '2026-11-21T10:00:00Z',
          },
        },
        201,
      ),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Invite user' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/^Email/), 'new@example.com');
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'New User');
    await userEvent.click(await within(dialog).findByRole('checkbox', { name: /Auditor/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create and get link' }));

    const notice = await screen.findByTestId('activation-link');
    expect(notice).toHaveTextContent(`https://kb.example.test/activate#token=${ACTIVATION_TOKEN}`);
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'POST');
    expect(await request!.json()).toEqual({
      email: 'new@example.com',
      display_name: 'New User',
      roles: ['member', 'auditor'],
    });
    expect(browserStorageDump()).not.toContain(ACTIVATION_TOKEN);
  });

  it('invites a user by email: no link on screen, the worker mails it', async () => {
    const { fetchMock } = renderAt('/admin/users', ADMIN_SESSION, {
      'GET /users': page([]),
      'POST /users': jsonResponse({ user: USER, activation: null, invitation_queued: true }, 201),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Invite user' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/^Email/), 'new@example.com');
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'New User');
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /activation link by email/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create and send' }));

    expect(await screen.findByText('The invitation is on its way to new@example.com.')).toBeInTheDocument();
    expect(screen.queryByTestId('activation-link')).toBeNull();
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'POST');
    expect(await request!.json()).toMatchObject({ email: 'new@example.com', send_invitation: true });
  });

  it('keeps the dialog open when mail is not configured', async () => {
    renderAt('/admin/users', ADMIN_SESSION, {
      'GET /users': page([]),
      'POST /users': problem(409, 'mail_not_configured'),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Invite user' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/^Email/), 'new@example.com');
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'New User');
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /activation link by email/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create and send' }));
    expect(await within(dialog).findByText(/Outgoing mail is not configured/)).toBeInTheDocument();
  });

  it('sends a new invitation by email to an invited user', async () => {
    const { fetchMock } = renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse(USER),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
      [`POST /users/${USER.id}/invitation`]: new Response(null, { status: 202 }),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Send invitation by email' }));
    expect(
      await screen.findByText(/A new activation link is on its way to new@example.com/),
    ).toBeInTheDocument();
    const [request] = fetchMock.mock.calls
      .map(requestOf)
      .filter((item) => item.method === 'POST' && item.url.endsWith('/invitation'));
    expect(request!.headers.get(CSRF_HEADER)).toBe('csrf-token-from-server');
  });

  it('does not offer the invitation to an active user', async () => {
    renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active' }),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
    });
    expect(await screen.findByRole('heading', { name: 'New User' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Send invitation by email' })).toBeNull();
  });

  it('shows the email conflict from the server', async () => {
    renderAt('/admin/users', ADMIN_SESSION, {
      'GET /users': page([]),
      'POST /users': problem(409, 'email_taken'),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Invite user' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/^Email/), 'taken@example.com');
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'Taken');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create and get link' }));
    expect(await within(dialog).findByText('A user with this email already exists.')).toBeInTheDocument();
  });

  it('explains the last-administrator rule on the user page', async () => {
    renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active', roles: ['admin'] }),
      [`PUT /users/${USER.id}/roles`]: problem(409, 'last_administrator'),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
    });
    await userEvent.click(await screen.findByRole('checkbox', { name: /Administrator/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save roles' }));
    expect(await screen.findByText(/at least one active administrator/)).toBeInTheDocument();
  });

  it('changes the email and sends only the changed field with the CSRF token', async () => {
    let current = { ...USER, status: 'active' };
    const { fetchMock } = renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: () => jsonResponse(current),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
      [`PATCH /users/${USER.id}`]: () => {
        current = { ...current, email: 'moved@example.com' };
        return jsonResponse(current);
      },
    });
    const email = await screen.findByLabelText(/^Email/);
    const save = screen.getByRole('button', { name: 'Save profile' });
    expect(save).toBeDisabled();
    await userEvent.clear(email);
    await userEvent.type(email, ' Moved@Example.com ');
    await userEvent.click(save);
    expect(await screen.findByText('Profile saved.')).toBeInTheDocument();
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'PATCH');
    expect(request!.headers.get(CSRF_HEADER)).toBe(ADMIN_SESSION.csrf_token);
    expect(await request!.json()).toEqual({ email: 'Moved@Example.com' });
    expect(await screen.findByText('moved@example.com')).toBeInTheDocument();
  });

  it('shows a taken email and an invalid email from the server', async () => {
    let reply = problem(409, 'email_taken');
    renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active' }),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
      [`PATCH /users/${USER.id}`]: () => reply,
    });
    const email = await screen.findByLabelText(/^Email/);
    await userEvent.clear(email);
    await userEvent.type(email, 'taken@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }));
    expect(await screen.findByText('A user with this email already exists.')).toBeInTheDocument();

    reply = problem(422, 'validation_failed', {
      errors: [{ field: 'body.email', code: 'invalid_email', message: 'Enter a valid email address.' }],
    });
    await userEvent.type(email, 'x');
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }));
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument();
  });

  it('does not offer profile editing without users.manage', async () => {
    renderAt(
      `/admin/users/${USER.id}`,
      { ...ADMIN_SESSION, permissions: ['users.read'] },
      {
        [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active' }),
        [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [] }),
      },
    );
    expect(await screen.findByText(USER.email)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save profile' })).not.toBeInTheDocument();
  });

  it('shows how the user signs in and unlinks an identity with the CSRF token', async () => {
    let linked = true;
    const { fetchMock } = renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active' }),
      [`GET /users/${USER.id}/identities`]: () => jsonResponse({ items: linked ? [IDENTITY] : [] }),
      [`DELETE /users/${USER.id}/identities/${IDENTITY.id}`]: () => {
        linked = false;
        return new Response(null, { status: 204 });
      },
    });

    const row = await screen.findByTestId('identity-row');
    expect(row).toHaveTextContent('new@example.com');
    expect(row).toHaveTextContent(IDENTITY.issuer);
    expect(screen.getByText(/Password: not set/)).toBeInTheDocument();

    await userEvent.click(within(row).getByRole('button', { name: 'Unlink' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm unlink' }));

    expect(await screen.findByText('No linked identities.')).toBeInTheDocument();
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'DELETE');
    expect(request!.url).toContain(`/users/${USER.id}/identities/${IDENTITY.id}`);
    expect(request!.headers.get(CSRF_HEADER)).toBe(ADMIN_SESSION.csrf_token);
  });

  it('shows the unlink error from the server', async () => {
    renderAt(`/admin/users/${USER.id}`, ADMIN_SESSION, {
      [`GET /users/${USER.id}`]: jsonResponse({ ...USER, status: 'active', has_password: true }),
      [`GET /users/${USER.id}/identities`]: jsonResponse({ items: [IDENTITY] }),
      [`DELETE /users/${USER.id}/identities/${IDENTITY.id}`]: problem(404, 'not_found'),
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Unlink' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm unlink' }));
    expect(await screen.findByText('Identity not unlinked')).toBeInTheDocument();
    expect(screen.getByText('Password: set')).toBeInTheDocument();
    expect(screen.getByTestId('identity-row')).toBeInTheDocument();
  });

  it('does not offer the admin role for groups and saves group roles', async () => {
    const { fetchMock } = renderAt(`/admin/groups/${GROUP.id}`, ADMIN_SESSION, {
      [`GET /groups/${GROUP.id}`]: jsonResponse(GROUP),
      [`PUT /groups/${GROUP.id}/roles`]: jsonResponse({ ...GROUP, roles: ['member', 'auditor'] }),
      'GET /users': page([]),
    });
    expect(await screen.findByRole('checkbox', { name: /Auditor/ })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /Administrator/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('checkbox', { name: /Auditor/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save roles' }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.map(requestOf).some((item) => item.method === 'PUT')).toBe(true);
    });
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'PUT');
    expect(await request!.json()).toEqual({ roles: ['member', 'auditor'] });
  });
});

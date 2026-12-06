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
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
  chooseOption,
} from '../../test/utils';
import { toInstant } from './auditApi';

const AUDITOR = { ...ADMIN_SESSION, permissions: ['audit.read'] };
const ACTOR = '0190a000-0000-7000-8000-0000000000a1';

function event(id: string, action: string, outcome: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    created_at: '2026-11-26T10:00:00Z',
    actor_type: 'user',
    actor_user_id: ACTOR,
    action,
    target_type: 'user',
    target_id: '0190a000-0000-7000-8000-0000000000b2',
    outcome,
    correlation_id: 'req-1',
    ip_address: '203.0.113.7',
    user_agent: 'test',
    details: {},
    actor: { id: ACTOR, display_name: 'Anna Admin', email: 'anna@example.com' },
    target_label: 'Boris Member <boris@example.com>',
    ...extra,
  };
}

const page = (items: unknown[], next: string | null = null) =>
  jsonResponse({ items, next_cursor: next, has_more: next !== null });

function renderAt(path: string, session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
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

function auditUrls(fetchMock: ReturnType<typeof mockApi>): URL[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => new URL(request.url).pathname.endsWith('/audit/events'))
    .map((request) => new URL(request.url));
}

describe('audit log page', () => {
  it('is hidden from a member and requests no events', async () => {
    const fetchMock = renderAt('/admin/audit', MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(accountMenuItem('Settings')).toBeNull();
    expect(auditUrls(fetchMock)).toHaveLength(0);
  });

  it('lists events for an auditor in words, read only', async () => {
    renderAt('/admin/audit', AUDITOR, {
      'GET /audit/events': page([
        event('e1', 'auth.login.failed', 'denied', {
          actor_type: 'anonymous',
          actor_user_id: null,
          actor: null,
          target_type: null,
          target_id: null,
          target_label: null,
          details: { reason: 'invalid_password' },
        }),
        event('e2', 'user.created', 'success'),
        event('e3', 'group.deleted', 'success', {
          target_type: 'group',
          target_id: '0190a000-0000-7000-8000-0000000000c3',
          target_label: null,
        }),
        event('e4', 'future.action', 'success', { actor: null, target_type: null, target_id: null }),
      ]),
    });
    await screen.findByTestId('current-user');
    expect(accountMenuItem('Settings')).toHaveAttribute('href', '/admin');
    const [failed, created, deleted, unknown] = (await screen.findAllByTestId('audit-row')) as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    expect(within(failed).getByText('Failed sign-in')).toBeInTheDocument();
    expect(within(failed).getByText('Failed sign-in')).toHaveAttribute('title', 'auth.login.failed');
    expect(within(failed).getByText('denied')).toBeInTheDocument();
    expect(within(failed).getByText('Anonymous')).toBeInTheDocument();
    expect(within(failed).getByText('reason=invalid_password')).toBeInTheDocument();
    // Who and about whom, by name; the auditor cannot open user pages, so no links.
    expect(within(created).getByText('User invited')).toBeInTheDocument();
    expect(within(created).getByText('Anna Admin')).toBeInTheDocument();
    expect(within(created).getByText('anna@example.com')).toBeInTheDocument();
    expect(within(created).getByText('Boris Member <boris@example.com>')).toBeInTheDocument();
    expect(within(created).queryByRole('link')).toBeNull();
    expect(within(created).getByText('203.0.113.7')).toBeInTheDocument();
    // A deleted object keeps its type and a short ID.
    expect(within(deleted).getByText('Group')).toBeInTheDocument();
    expect(within(deleted).getByText('deleted or hidden · 0190a000')).toBeInTheDocument();
    // An actor without a user and an action this frontend does not know yet.
    expect(within(unknown).getByText('Deleted user')).toBeInTheDocument();
    expect(within(unknown).getByText('future.action')).toBeInTheDocument();
    expect(screen.queryAllByRole('button', { name: /delete|edit/i })).toHaveLength(0);
  });

  it('links people and objects for an administrator', async () => {
    renderAt(
      '/admin/audit',
      { ...ADMIN_SESSION, permissions: [...ADMIN_SESSION.permissions, 'audit.read'] },
      {
        'GET /audit/events': page([event('e1', 'user.created', 'success')]),
      },
    );
    const row = await screen.findByTestId('audit-row');
    expect(within(row).getByRole('link', { name: 'Anna Admin' })).toHaveAttribute(
      'href',
      `/admin/users/${ACTOR}`,
    );
    expect(within(row).getByRole('link', { name: 'Boris Member <boris@example.com>' })).toHaveAttribute(
      'href',
      '/admin/users/0190a000-0000-7000-8000-0000000000b2',
    );
  });

  it('searches by name or email and by readable action, without IDs', async () => {
    const fetchMock = renderAt('/admin/audit', AUDITOR, { 'GET /audit/events': page([]) });
    const user = userEvent.setup();
    expect(await screen.findByText('No events match.')).toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: 'Who' }), 'anna');
    await chooseOption(user, screen.getByRole('combobox', { name: 'Action' }), 'Signed out');
    await chooseOption(user, screen.getByRole('combobox', { name: 'Outcome' }), 'denied');
    await chooseOption(user, screen.getByRole('combobox', { name: 'Object type' }), 'Group');
    await waitFor(() => {
      const last = auditUrls(fetchMock).at(-1);
      expect(last?.searchParams.get('actor')).toBe('anna');
      expect(last?.searchParams.get('action')).toBe('auth.logout');
      expect(last?.searchParams.get('outcome')).toBe('denied');
      expect(last?.searchParams.get('target_type')).toBe('group');
    });
    await user.click(screen.getByRole('button', { name: 'Reset filters' }));
    await waitFor(() => {
      expect([...(auditUrls(fetchMock).at(-1)?.searchParams.keys() ?? [])]).toEqual(['limit']);
    });
    for (const url of auditUrls(fetchMock)) {
      for (const key of url.searchParams.keys()) {
        expect([
          'action',
          'actor',
          'target_type',
          'target_id',
          'outcome',
          'from',
          'to',
          'cursor',
          'limit',
        ]).toContain(key);
      }
    }
  });

  it('narrows to one person or one object from a row', async () => {
    const fetchMock = renderAt('/admin/audit', AUDITOR, {
      'GET /audit/events': page([event('e1', 'user.created', 'success')]),
    });
    const user = userEvent.setup();
    const row = await screen.findByTestId('audit-row');
    await user.click(within(row).getByRole('button', { name: 'Show only events by Anna Admin' }));
    expect(screen.getByRole('textbox', { name: 'Who' })).toHaveValue('anna@example.com');
    await user.click(
      within(await screen.findByTestId('audit-row')).getByRole('button', {
        name: 'Show only events about this object',
      }),
    );
    expect(screen.getByTestId('target-filter')).toHaveTextContent('Object: Boris Member <boris@example.com>');
    await waitFor(() => {
      const last = auditUrls(fetchMock).at(-1);
      expect(last?.searchParams.get('actor')).toBe('anna@example.com');
      expect(last?.searchParams.get('target_type')).toBe('user');
      expect(last?.searchParams.get('target_id')).toBe('0190a000-0000-7000-8000-0000000000b2');
    });
    await user.click(screen.getByRole('button', { name: 'Show all objects' }));
    await waitFor(() => {
      expect(auditUrls(fetchMock).at(-1)?.searchParams.has('target_id')).toBe(false);
    });
  });

  it('converts a local time to an instant and ignores an empty or invalid one', () => {
    expect(toInstant('')).toBeUndefined();
    expect(toInstant('nonsense')).toBeUndefined();
    expect(toInstant('2026-11-26T10:00')).toBe(new Date('2026-11-26T10:00').toISOString());
  });

  it('shows the error when the backend refuses', async () => {
    renderAt('/admin/audit', AUDITOR, { 'GET /audit/events': problem(403, 'permission_denied') });
    expect(await screen.findByText('Cannot load the audit log')).toBeInTheDocument();
  });
});

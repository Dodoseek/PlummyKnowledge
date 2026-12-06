import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import {
  ADMIN_SESSION,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  requestOf,
} from '../../test/utils';

const ZERO = {
  requests: 0,
  errors: 0,
  tokens_unknown: 0,
  input_tokens: 0,
  cached_input_tokens: 0,
  cache_write_tokens: 0,
  output_tokens: 0,
  reasoning_tokens: 0,
  compute_ms: 0,
  cost_estimate: '0',
  cost_billed: null,
  cost_total: '0',
  cost_source: 'estimate',
  cached_savings: '0',
};
const NO_USAGE = {
  current: { from: '2026-12-01', to: '2026-12-06', totals: ZERO },
  previous: { from: '2026-11-25', to: '2026-11-30', totals: ZERO },
  completeness: { currency: 'USD', tokens_unknown_share: 0, unpriced_token_share: 0, billing: [] },
  limit: null,
};

const MANAGER = {
  ...ADMIN_SESSION,
  permissions: [...ADMIN_SESSION.permissions, 'usage.read', 'providers.manage'],
};
const PROVIDER = '0190a000-0000-7000-8000-000000000701';
const LIMIT = {
  limit_id: 'l1',
  threshold: 100,
  used_percent: 100,
  spent: '800.000000',
  amount: '800',
  currency: 'USD',
  month: '2026-12-01',
};

const NOTIFICATIONS = [
  {
    id: 'n1',
    kind: 'usage_limit_reached',
    params: { ...LIMIT, scope: 'provider', scope_id: PROVIDER, hard: true },
    created_at: '2026-12-06T10:00:00Z',
    read_at: null,
  },
  {
    id: 'n2',
    kind: 'usage_limit_threshold',
    params: {
      ...LIMIT,
      scope: 'user',
      scope_id: MEMBER_SESSION.user.id,
      threshold: 80,
      spent: '84.2',
      amount: '100',
      hard: false,
    },
    created_at: '2026-12-05T10:00:00Z',
    read_at: null,
  },
  {
    id: 'n3',
    kind: 'billing_sync_failed',
    params: { provider_id: PROVIDER, failures: 3, error_code: 'billing_key_invalid' },
    created_at: '2026-12-04T10:00:00Z',
    read_at: '2026-12-04T11:00:00Z',
  },
  { id: 'n4', kind: 'something_new', params: {}, created_at: '2026-12-03T10:00:00Z', read_at: null },
];

function renderAt(path: string, session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /auth/oidc/config': jsonResponse({ enabled: false, password_login_enabled: true }),
    'GET /auth/sessions': jsonResponse({ items: [], next_cursor: null, has_more: false }),
    'GET /me/usage/summary': jsonResponse(NO_USAGE),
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

const posts = (fetchMock: ReturnType<typeof mockApi>) =>
  fetchMock.mock.calls
    .map(requestOf)
    .filter((request) => request.method === 'POST')
    .map((request) => new URL(request.url).pathname);

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('notification bell', () => {
  it('shows the unread count and the notifications in words', async () => {
    const user = userEvent.setup();
    const { fetchMock, router } = renderAt('/account', MANAGER, {
      'GET /me/notifications/unread-count': jsonResponse({ unread: 3 }),
      'GET /me/notifications': jsonResponse({ items: NOTIFICATIONS, next_cursor: null }),
      'POST /me/notifications/n1/read': new Response(null, { status: 204 }),
      'POST /me/notifications/read-all': jsonResponse({ marked: 3 }),
    });
    const bell = await screen.findByRole('button', { name: 'Notifications: 3 unread' });
    expect(screen.getByTestId('notification-count')).toHaveTextContent('3');
    await user.click(bell);

    const items = await screen.findAllByTestId('notification');
    expect(items).toHaveLength(4);
    expect(items[0]).toHaveTextContent('Hard limit reached');
    expect(items[0]).toHaveTextContent(
      'A provider: $800.00 of $800.00 spent this month. New AI requests are stopped',
    );
    expect(items[0]).toHaveAttribute('data-unread', 'true');
    expect(items[1]).toHaveTextContent('80 % of a monthly limit');
    expect(items[1]).toHaveTextContent('A person: $84.20 of $100.00 spent this month.');
    expect(items[2]).toHaveTextContent('Billing does not sync');
    expect(items[2]).toHaveTextContent('3 attempts in a row failed. The key is not an admin key');
    expect(items[2]).toHaveAttribute('data-unread', 'false');
    // The popover is visible once its opening animation ends.
    expect(
      await within(items[2]!).findByRole('link', { name: 'Check the provider settings' }),
    ).toHaveAttribute('href', `/admin/providers/${PROVIDER}`);
    expect(items[3]).toHaveTextContent('Notification');

    await user.click(within(items[0]!).getByRole('button', { name: 'Mark read' }));
    await user.click(screen.getByRole('button', { name: 'Mark all read' }));
    await waitFor(() => {
      expect(posts(fetchMock)).toEqual([
        '/api/v1/me/notifications/n1/read',
        '/api/v1/me/notifications/read-all',
      ]);
    });

    await user.click(within(items[0]!).getByRole('link', { name: 'Open the limits' }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/admin/usage');
    });
    expect(router.state.location.search).toBe('?tab=limits');
  });

  it('is hidden from someone who gets no notifications', async () => {
    renderAt('/account', MEMBER_SESSION);
    expect(await screen.findByRole('heading', { name: 'My account' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Notifications/ })).toBeNull();
  });

  it('shows a personal limit to its person, without the administration link', async () => {
    const user = userEvent.setup();
    renderAt('/account', MEMBER_SESSION, {
      'GET /me/notifications/unread-count': jsonResponse({ unread: 1 }),
      'GET /me/notifications': jsonResponse({ items: [NOTIFICATIONS[1]], next_cursor: null }),
    });
    await user.click(await screen.findByRole('button', { name: 'Notifications: 1 unread' }));
    const item = await screen.findByTestId('notification');
    expect(item).toHaveTextContent('Your personal limit: $84.20 of $100.00 spent this month.');
    expect(within(item).queryByRole('link')).toBeNull();
  });

  it('says when there is nothing to read', async () => {
    const user = userEvent.setup();
    renderAt('/account', MANAGER, {
      'GET /me/notifications': jsonResponse({ items: [], next_cursor: null }),
    });
    await user.click(await screen.findByRole('button', { name: 'Notifications' }));
    expect(await screen.findByText('No notifications yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Mark all read' })).toBeNull();
  });
});

describe('my usage on My account', () => {
  const totals = {
    ...ZERO,
    requests: 128,
    input_tokens: 1_200_000,
    output_tokens: 220_000,
    cost_estimate: '4.180000000000',
    cost_total: '4.180000000000',
  };

  it('shows this month, the personal limit, the daily chart and the top assistants', async () => {
    const { fetchMock } = renderAt('/account', MEMBER_SESSION, {
      'GET /me/usage/summary': jsonResponse({
        ...NO_USAGE,
        current: { ...NO_USAGE.current, totals },
        limit: {
          id: 'l9',
          scope: 'user',
          scope_id: MEMBER_SESSION.user.id,
          period: 'month',
          amount: '10',
          currency: 'USD',
          hard: true,
          thresholds: [80, 100],
          notify_email: true,
          spent: '4.18',
          used_percent: 41,
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      }),
      'GET /me/usage/timeseries': jsonResponse({
        from: '2026-12-01',
        to: '2026-12-02',
        interval: 'day',
        group_by: null,
        series: [
          {
            group: null,
            label: null,
            points: [
              { bucket_start: '2026-12-01T00:00:00Z', source: 'estimate', values: { cost_total: '1.5' } },
              { bucket_start: '2026-12-02T00:00:00Z', source: 'estimate', values: { cost_total: '2.68' } },
            ],
          },
        ],
        previous: null,
        completeness: NO_USAGE.completeness,
      }),
      'GET /me/usage/breakdown': jsonResponse({
        from: '2026-12-01',
        to: '2026-12-06',
        group_by: 'assistant',
        items: [
          {
            key: 'a1',
            label: 'HR & Operations Policy',
            other: false,
            totals: { ...totals, cost_total: '2.40' },
            month_cost: '2.40',
            sparkline: [],
          },
          {
            key: 'a2',
            label: null,
            other: false,
            totals: { ...totals, cost_total: '1.18' },
            month_cost: '1.18',
            sparkline: [],
          },
          {
            key: null,
            label: null,
            other: true,
            totals: { ...totals, cost_total: '0.60' },
            month_cost: '0.60',
            sparkline: [],
          },
        ],
        completeness: NO_USAGE.completeness,
      }),
    });
    expect(await screen.findByTestId('my-usage-total')).toHaveTextContent('1.4M tokens · $4.18');
    expect(screen.getByText('This month across 128 requests')).toBeInTheDocument();
    const limit = screen.getByTestId('usage-limit');
    expect(limit).toHaveTextContent('Your monthly limit');
    expect(limit).toHaveTextContent('Hard limit');
    expect(limit).toHaveTextContent('$4.18 / $10.00');
    expect(await screen.findByRole('img', { name: /My spend by day, .*: \$4\.18/ })).toBeInTheDocument();
    const assistants = await screen.findAllByTestId('my-usage-assistant');
    expect(assistants).toHaveLength(2);
    expect(assistants[0]).toHaveTextContent('HR & Operations Policy$2.40');
    expect(assistants[1]).toHaveTextContent('Deleted assistant');
    // The user comes from the session: the request names no one.
    const summary = fetchMock.mock.calls
      .map(requestOf)
      .find((request) => new URL(request.url).pathname.endsWith('/me/usage/summary'));
    const params = new URL(summary?.url ?? 'http://x').searchParams;
    expect(params.has('user_id')).toBe(false);
    expect(params.get('from')).toMatch(/^\d{4}-\d{2}-01$/);
  });

  it('says so when AI was not used this month, without loading more', async () => {
    const { fetchMock } = renderAt('/account', MEMBER_SESSION);
    expect(await screen.findByText('You have not used AI this month.')).toBeInTheDocument();
    const paths = fetchMock.mock.calls.map((call) => new URL(requestOf(call).url).pathname);
    expect(paths.some((path) => path.endsWith('/me/usage/timeseries'))).toBe(false);
    expect(paths.some((path) => path.endsWith('/me/usage/breakdown'))).toBe(false);
  });
});

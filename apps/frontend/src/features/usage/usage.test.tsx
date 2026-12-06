import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { PHONE_WIDTH, setViewportWidth } from '../../test/viewport';
import {
  ADMIN_SESSION,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
  chooseOption,
  optionLabels,
} from '../../test/utils';
import { formatMoney, formatRequestCost, percentChange, sumMoney } from './format';
import { isValidPeriod, presetPeriod, shiftPeriod } from './period';
import { parseAmount, parsePrice, plainAmount } from './limitForm';
import { chartSeries } from './series';
import type { UsageTimeseries, UsageTotals } from './usageApi';

const ANALYST = { ...ADMIN_SESSION, permissions: [...ADMIN_SESSION.permissions, 'usage.read'] };
const MANAGER = { ...ANALYST, permissions: [...ANALYST.permissions, 'providers.manage'] };
const OPENAI = '0190a000-0000-7000-8000-000000000701';
const OLLAMA = '0190a000-0000-7000-8000-000000000702';
const ANNA = '0190a000-0000-7000-8000-000000000703';

function totals(overrides: Partial<UsageTotals> = {}): UsageTotals {
  return {
    requests: 120,
    errors: 3,
    tokens_unknown: 0,
    input_tokens: 150_000,
    cached_input_tokens: 20_000,
    cache_write_tokens: 0,
    output_tokens: 34_200,
    reasoning_tokens: 0,
    compute_ms: 0,
    cost_estimate: '12.500000000000',
    cost_billed: '10.000000000000',
    cost_total: '12.340000000000',
    cost_source: 'mixed',
    cached_savings: '0.100000000000',
    ...overrides,
  };
}

const COMPLETENESS = { currency: 'USD', tokens_unknown_share: 0, unpriced_token_share: 0, billing: [] };

function summary(current: Partial<UsageTotals> = {}, previous: Partial<UsageTotals> = {}) {
  return {
    current: { from: '2026-11-07', to: '2026-12-06', totals: totals(current) },
    previous: {
      from: '2026-10-08',
      to: '2026-11-06',
      totals: totals({ cost_total: '10.000000000000', ...previous }),
    },
    completeness: COMPLETENESS,
  };
}

const TIMESERIES: UsageTimeseries = {
  from: '2026-12-05',
  to: '2026-12-06',
  interval: 'day',
  group_by: null,
  series: [
    {
      group: null,
      label: null,
      points: [
        { bucket_start: '2026-12-05T00:00:00Z', source: 'billed', values: { cost_total: '8.000000000000' } },
        {
          bucket_start: '2026-12-06T00:00:00Z',
          source: 'estimate',
          values: { cost_total: '4.340000000000' },
        },
      ],
    },
  ],
  previous: null,
  completeness: COMPLETENESS,
};

function breakdown(group: string) {
  const items =
    group === 'provider'
      ? [
          {
            key: OPENAI,
            label: 'OpenAI — production',
            other: false,
            totals: totals({ cost_total: '12.340000000000' }),
            month_cost: '20.000000000000',
            sparkline: ['1.0', '2.0', '3.0'],
          },
          {
            key: OLLAMA,
            label: null,
            other: false,
            totals: totals({ cost_total: '0.000000140000', input_tokens: 1000, output_tokens: 420 }),
            month_cost: '0.000000140000',
            sparkline: [],
          },
          {
            key: null,
            label: null,
            other: true,
            totals: totals({ cost_total: '1204331.080000000000' }),
            month_cost: '0',
            sparkline: [],
          },
        ]
      : group === 'user'
        ? [
            {
              key: ANNA,
              label: 'Anna Kuznetsova',
              other: false,
              totals: totals(),
              month_cost: '1.0',
              sparkline: [],
            },
          ]
        : [];
  return { from: '2026-11-07', to: '2026-12-06', group_by: group, items, completeness: COMPLETENESS };
}

const LIMITS = {
  items: [
    {
      id: 'l1',
      scope: 'instance',
      scope_id: null,
      period: 'month',
      amount: '1000.000000000000',
      currency: 'USD',
      hard: false,
      thresholds: [50, 80, 100],
      notify_email: true,
      spent: '842.100000000000',
      used_percent: 84,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
    {
      id: 'l2',
      scope: 'provider',
      scope_id: OPENAI,
      period: 'month',
      amount: '800.000000000000',
      currency: 'USD',
      hard: true,
      thresholds: [50, 80, 100],
      notify_email: true,
      spent: '800.000000000000',
      used_percent: 100,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
  ],
};

const groupOf = (request: Request) => new URL(request.url).searchParams.get('group_by') ?? 'model';

function usageHandlers(overrides: Parameters<typeof mockApi>[0] = {}) {
  return {
    'GET /usage/summary': jsonResponse(summary()),
    'GET /usage/timeseries': jsonResponse(TIMESERIES),
    'GET /usage/breakdown': (_init: RequestInit | undefined, request: Request) =>
      jsonResponse(breakdown(groupOf(request))),
    'GET /usage/limits': jsonResponse(LIMITS),
    ...overrides,
  };
}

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
  return { fetchMock, router };
}

function usageRequests(fetchMock: ReturnType<typeof mockApi>, path: string): URL[] {
  return fetchMock.mock.calls
    .map((call) => new URL(requestOf(call).url))
    .filter((url) => url.pathname.endsWith(path));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

async function bodyOf(fetchMock: ReturnType<typeof mockApi>, method: string, path: string): Promise<unknown> {
  const request = fetchMock.mock.calls
    .map(requestOf)
    .filter((candidate) => candidate.method === method && new URL(candidate.url).pathname.endsWith(path))
    .at(-1);
  expect(request).toBeDefined();
  return request?.json();
}

const PROVIDERS = {
  items: [
    { id: OPENAI, name: 'OpenAI — production' },
    { id: OLLAMA, name: 'On-prem Ollama' },
  ],
  next_cursor: null,
  has_more: false,
};

describe('AI usage page', () => {
  it('shows the spend, its source, the change and the chart', async () => {
    renderAt('/admin/usage', ANALYST, usageHandlers());
    expect(await screen.findByTestId('usage-total')).toHaveTextContent('$12.34');
    // Until the chart arrives, the caption only knows the total is mixed.
    await waitFor(() => {
      expect(screen.getByTestId('usage-source')).toHaveTextContent(
        'Billed for 1 of 2 days, estimate for the rest',
      );
    });
    expect(screen.getAllByTestId('usage-change')[0]).toHaveTextContent('▲ 23 % vs previous period');
    // The chart's numbers are also in a table for screen readers, exactly as the API sent them.
    const chart = await screen.findByRole('img', { name: /Spend for .*: \$12\.34/ });
    expect(screen.getByRole('table', { name: 'Spend by period' })).toHaveTextContent('$8.00');
    expect(screen.getByText('Billed')).toBeInTheDocument();
    expect(screen.getByText('Estimate')).toBeInTheDocument();

    chart.focus();
    fireEvent.keyDown(chart, { key: 'ArrowRight' });
    const tooltip = await screen.findByTestId('chart-tooltip');
    expect(tooltip).toHaveTextContent('$8.00');
    expect(tooltip).toHaveTextContent('Billed by the provider');
    fireEvent.keyDown(chart, { key: 'ArrowRight' });
    expect(screen.getByTestId('chart-tooltip')).toHaveTextContent('Estimate from the price list');
  });

  it('breaks the spend down with exact tiny and large sums, deleted objects and limits', async () => {
    renderAt('/admin/usage', ANALYST, usageHandlers());
    const table = await screen.findByTestId('usage-breakdown');
    const rows = within(table).getAllByTestId('usage-breakdown-row');
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent('OpenAI — production');
    expect(rows[0]).toHaveTextContent('$20.00');
    expect(rows[0]).toHaveTextContent('$800.00'); // its limit
    expect(rows[1]).toHaveTextContent('Deleted provider');
    expect(rows[1]).toHaveTextContent('$0.00000014');
    expect(rows[2]).toHaveTextContent('Other');
    expect(rows[2]).toHaveTextContent('$1,204,331.08');

    await userEvent.setup().click(screen.getByRole('tab', { name: 'People' }));
    await waitFor(() => {
      expect(within(screen.getByTestId('usage-breakdown')).getByText('Anna Kuznetsova')).toBeInTheDocument();
    });
  });

  it('shows the month limits, hard and notify-only', async () => {
    renderAt('/admin/usage', ANALYST, usageHandlers());
    const limits = await screen.findAllByTestId('usage-limit');
    // The fullest first.
    expect(limits[0]).toHaveTextContent('OpenAI — production');
    expect(limits[0]).toHaveTextContent('Hard limit');
    expect(limits[0]).toHaveTextContent('Requests stopped');
    expect(limits[0]).toHaveTextContent('$800.00 / $800.00');
    expect(limits[1]).toHaveTextContent('Whole installation');
    expect(limits[1]).toHaveTextContent('Notify only');
    expect(limits[1]).toHaveTextContent('$842.10 / $1,000.00');
    expect(within(limits[1]!).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '84');
  });

  it('filters by a provider used in the period', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/admin/usage', ANALYST, usageHandlers());
    const provider = await screen.findByRole('combobox', { name: 'Provider' });
    await waitFor(async () => {
      expect(await optionLabels(user, provider)).toContain('OpenAI — production');
    });
    await chooseOption(user, provider, OPENAI);
    await waitFor(() => {
      expect(
        usageRequests(fetchMock, '/usage/summary').some(
          (url) => url.searchParams.get('provider_id') === OPENAI,
        ),
      ).toBe(true);
    });
    const [first] = usageRequests(fetchMock, '/usage/summary');
    expect(first?.searchParams.get('from')).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(first?.searchParams.has('provider_id')).toBe(false);
  });

  it('opens the filters in a drawer on a phone and counts them', async () => {
    setViewportWidth(PHONE_WIDTH);
    const user = userEvent.setup();
    renderAt('/admin/usage', ANALYST, usageHandlers());
    expect(await screen.findByTestId('usage-total')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Provider' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Filters' }));
    const drawer = await screen.findByRole('dialog');
    const provider = within(drawer).getByRole('combobox', { name: 'Provider' });
    await waitFor(async () => {
      expect(await optionLabels(user, provider)).toContain('OpenAI — production');
    });
    await chooseOption(user, provider, OPENAI);
    await user.click(within(drawer).getByRole('button', { name: 'Apply' }));
    expect(await screen.findByRole('button', { name: 'Filters 1' })).toBeInTheDocument();
  });

  it('switches to the overview with tiles from ?tab=overview', async () => {
    renderAt('/admin/usage?tab=overview', ANALYST, usageHandlers());
    const overview = await screen.findByTestId('usage-overview');
    expect(overview).toHaveTextContent('$12.34');
    expect(overview).toHaveTextContent('184.2K'); // 150 000 input + 34 200 output tokens
    expect(overview).toHaveTextContent('120');
    expect(overview).toHaveTextContent('2.5 % of requests');
  });

  it('explains an empty period', async () => {
    renderAt(
      '/admin/usage',
      ANALYST,
      usageHandlers({ 'GET /usage/summary': jsonResponse(summary({ requests: 0, cost_total: '0' })) }),
    );
    expect(await screen.findByTestId('empty-state')).toHaveTextContent('No AI requests in this period.');
    expect(screen.queryByTestId('usage-total')).toBeNull();
  });

  it('reports a failed request', async () => {
    renderAt(
      '/admin/usage',
      ANALYST,
      usageHandlers({ 'GET /usage/summary': problem(500, 'internal_error') }),
    );
    expect(await screen.findByText('Cannot load AI usage')).toBeInTheDocument();
  });

  it('shows the refusal when the backend denies usage.read', async () => {
    renderAt(
      '/admin/usage',
      ANALYST,
      usageHandlers({ 'GET /usage/summary': problem(403, 'permission_denied') }),
    );
    expect(await screen.findByText('Cannot load AI usage')).toBeInTheDocument();
  });

  it('is neither offered nor loaded without usage.read', async () => {
    const { fetchMock } = renderAt('/admin/usage', ADMIN_SESSION, usageHandlers());
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(usageRequests(fetchMock, '/usage/summary')).toHaveLength(0);
  });

  it('is listed in the administration only with usage.read', async () => {
    renderAt('/admin', ANALYST, usageHandlers());
    expect(await screen.findByRole('link', { name: 'Analytics' })).toHaveAttribute('href', '/admin/usage');
  });

  it('is not listed in the administration without usage.read', async () => {
    renderAt('/admin', { ...MEMBER_SESSION, permissions: ['chat.use', 'users.read'] });
    await screen.findByRole('link', { name: 'Users' });
    expect(screen.queryByRole('link', { name: 'Analytics' })).toBeNull();
  });
});

describe('usage helpers', () => {
  it('formats money from its decimal string without losing tiny or large sums', () => {
    expect(formatMoney('0.000000140000', 'en')).toBe('$0.00000014');
    expect(formatMoney('0.005', 'en')).toBe('$0.005');
    expect(formatMoney('0.01', 'en')).toBe('$0.01');
    expect(formatMoney('1204331.080000000000', 'en')).toBe('$1,204,331.08');
    expect(formatMoney('0', 'en')).toBe('$0.00');
    expect(formatMoney('not a number', 'en')).toBe('$0.00');
    expect(formatRequestCost('0.010100000000', 'en')).toBe('$0.0101');
    expect(formatRequestCost('0.000000140000', 'en')).toBe('$0.00000014');
    expect(formatRequestCost('0', 'en')).toBe('$0');
    expect(formatRequestCost('2.5', 'en')).toBe('$2.50');
  });

  it('sums decimal strings exactly', () => {
    expect(sumMoney(['0.000000000001', '0.1', '0.2'])).toBe('0.300000000001');
    expect(sumMoney([])).toBe('0.000000000000');
    expect(sumMoney(['-1.5', '1'])).toBe('-0.500000000000');
  });

  it('compares with the previous period only when it had something', () => {
    expect(percentChange(12, 10)).toBe(20);
    expect(percentChange(5, 10)).toBe(-50);
    expect(percentChange(5, 0)).toBeNull();
  });

  it('builds periods in UTC dates and moves them', () => {
    expect(presetPeriod('7d', '2026-12-06')).toEqual({ from: '2026-11-30', to: '2026-12-06' });
    expect(presetPeriod('thisMonth', '2026-12-06')).toEqual({ from: '2026-12-01', to: '2026-12-06' });
    expect(presetPeriod('lastMonth', '2026-03-10')).toEqual({ from: '2026-02-01', to: '2026-02-28' });
    // A whole month moves by a month; another period by its length, never past today.
    expect(shiftPeriod({ from: '2026-11-01', to: '2026-11-30' }, -1, '2026-12-06')).toEqual({
      from: '2026-10-01',
      to: '2026-10-31',
    });
    expect(shiftPeriod({ from: '2026-11-25', to: '2026-11-30' }, 1, '2026-12-03')).toEqual({
      from: '2026-12-01',
      to: '2026-12-03',
    });
    expect(isValidPeriod({ from: '2026-12-02', to: '2026-12-01' }, '2026-12-06')).toBe(false);
    expect(isValidPeriod({ from: '2026-12-01', to: '2026-12-07' }, '2026-12-06')).toBe(false);
    expect(isValidPeriod({ from: '2025-01-01', to: '2026-12-06' }, '2026-12-06')).toBe(false); // > 400 days
  });

  it('keeps five series in color and sums the rest into "other"', () => {
    const point = (value: string) => ({
      bucket_start: '2026-12-06T00:00:00Z',
      source: 'estimate' as const,
      values: { cost_total: value },
    });
    const data: UsageTimeseries = {
      ...TIMESERIES,
      group_by: 'model',
      series: ['1', '7', '3', '6', '5', '4', '0.000000000001', '2'].map((value, index) => ({
        group: `m${index}`,
        label: null,
        points: [point(value)],
      })),
    };
    const lines = chartSeries(
      data,
      (series) => series.group ?? '',
      (key) => key,
      'en',
    );
    expect(lines.map((line) => line.key)).toEqual(['m1', 'm3', 'm4', 'm5', 'm2', 'other']);
    expect(lines.map((line) => line.color)).toEqual([
      'chart.1',
      'chart.2',
      'chart.3',
      'chart.4',
      'chart.5',
      'chart.other',
    ]);
    // 2 + 1 + 0.000000000001, exactly.
    expect(lines[5]?.points[0]?.display).toBe('$3.00');
    expect(lines[5]?.points[0]?.value).toBeCloseTo(3);
  });
});

describe('spending limits', () => {
  it('sets a hard limit on a provider chosen in the dialog', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=limits',
      MANAGER,
      usageHandlers({
        'GET /providers': jsonResponse(PROVIDERS),
        'POST /usage/limits': jsonResponse(LIMITS.items[1], 201),
      }),
    );
    expect(await screen.findByText(/Limits count the real-time estimate/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Set limit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    await chooseOption(user, within(dialog).getByRole('combobox', { name: 'Applies to' }), 'provider');
    const provider = within(dialog).getByRole('combobox', { name: /^Provider/ });
    // OpenAI already has a limit: the API allows one per provider.
    await waitFor(async () => {
      expect(await optionLabels(user, provider)).toContain('OpenAI — production — already has a limit');
    });
    await user.click(provider);
    expect(screen.getByRole('option', { name: 'OpenAI — production — already has a limit' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await chooseOption(user, provider, OLLAMA);
    await user.type(within(dialog).getByRole('textbox', { name: /Monthly amount/ }), '250,5');
    await user.click(within(dialog).getByRole('radio', { name: /Hard limit — stop new requests/ }));
    await user.click(within(dialog).getByRole('checkbox', { name: '50 %' }));
    await user.click(within(dialog).getByRole('checkbox', { name: 'By email' }));
    await user.click(within(dialog).getByRole('button', { name: 'Save limit' }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(await bodyOf(fetchMock, 'POST', '/usage/limits')).toEqual({
      scope: 'provider',
      scope_id: OLLAMA,
      amount: '250.5',
      hard: true,
      thresholds: [80, 100],
      notify_email: false,
    });
  });

  it('sets a limit from a breakdown row without asking what it applies to', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage',
      MANAGER,
      usageHandlers({ 'POST /usage/limits': jsonResponse(LIMITS.items[0], 201) }),
    );
    await screen.findByTestId('usage-breakdown');
    await user.click(screen.getByRole('button', { name: 'Set a limit for Deleted provider' }));
    const dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    expect(within(dialog).getByTestId('limit-applies-to')).toHaveTextContent('Deleted provider');
    expect(within(dialog).queryByRole('combobox', { name: 'Applies to' })).toBeNull();
    await user.type(within(dialog).getByRole('textbox', { name: /Monthly amount/ }), '10');
    await user.click(within(dialog).getByRole('button', { name: 'Save limit' }));
    expect(await bodyOf(fetchMock, 'POST', '/usage/limits')).toEqual({
      scope: 'provider',
      scope_id: OLLAMA,
      amount: '10',
      hard: false,
      thresholds: [50, 80, 100],
      notify_email: true,
    });
  });

  it('edits and removes an existing limit', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=limits',
      MANAGER,
      usageHandlers({
        'PATCH /usage/limits/l1': jsonResponse(LIMITS.items[0]),
        'DELETE /usage/limits/l2': new Response(null, { status: 204 }),
      }),
    );
    await user.click(await screen.findByRole('button', { name: 'Edit the limit of Whole installation' }));
    let dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    const amount = within(dialog).getByRole('textbox', { name: /Monthly amount/ });
    expect(amount).toHaveValue('1000');
    expect(within(dialog).getByRole('radio', { name: /Notify only/ })).toBeChecked();
    await user.clear(amount);
    await user.type(amount, '1500');
    await user.click(within(dialog).getByRole('radio', { name: /Hard limit/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Save limit' }));
    expect(await bodyOf(fetchMock, 'PATCH', '/usage/limits/l1')).toEqual({
      amount: '1500',
      hard: true,
      thresholds: [50, 80, 100],
      notify_email: true,
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });

    await user.click(screen.getByRole('button', { name: 'Edit the limit of OpenAI — production' }));
    dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    await user.click(within(dialog).getByRole('button', { name: 'Remove limit' }));
    // The first click only asks again.
    expect(usageRequests(fetchMock, '/usage/limits/l2')).toHaveLength(0);
    await user.click(within(dialog).getByRole('button', { name: 'Remove for good' }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.map(requestOf).some((request) => request.method === 'DELETE')).toBe(true);
    });
  });

  it('refuses an invalid amount and no threshold before asking the API', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=limits',
      MANAGER,
      usageHandlers({ 'GET /providers': jsonResponse(PROVIDERS) }),
    );
    await user.click(await screen.findByRole('button', { name: 'Set limit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    // The installation already has a limit, so a new one starts with a provider.
    const scope = within(dialog).getByRole('combobox', { name: 'Applies to' });
    expect(scope).toHaveAttribute('data-value', 'provider');
    await chooseOption(user, scope, 'instance');
    await user.type(within(dialog).getByRole('textbox', { name: /Monthly amount/ }), '0');
    for (const value of ['50 %', '80 %', '100 %']) {
      await user.click(within(dialog).getByRole('checkbox', { name: value }));
    }
    await user.click(within(dialog).getByRole('button', { name: 'Save limit' }));
    expect(
      within(dialog).getByText('Enter an amount greater than 0, for example 250 or 99.50.'),
    ).toBeInTheDocument();
    expect(within(dialog).getByText('Choose at least one threshold.')).toBeInTheDocument();
    // The installation already has a limit, so a second one is refused here too.
    expect(within(dialog).getByRole('alert')).toHaveTextContent('This already has a spending limit.');
    expect(fetchMock.mock.calls.map(requestOf).some((request) => request.method === 'POST')).toBe(false);
  });

  it('shows the refusal of the API', async () => {
    const user = userEvent.setup();
    renderAt(
      '/admin/usage?tab=limits',
      MANAGER,
      usageHandlers({
        'GET /usage/limits': jsonResponse({ items: [] }),
        'POST /usage/limits': problem(403, 'permission_denied'),
      }),
    );
    expect(await screen.findByText('No spending limits are set.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Set limit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
    await user.type(within(dialog).getByRole('textbox', { name: /Monthly amount/ }), '100');
    await user.click(within(dialog).getByRole('button', { name: 'Save limit' }));
    expect(await within(dialog).findByText('The limit is not saved')).toBeInTheDocument();
  });

  it('only shows the limits without providers.manage', async () => {
    renderAt('/admin/usage?tab=limits', ANALYST, usageHandlers());
    expect(await screen.findAllByTestId('usage-limit')).toHaveLength(2);
    expect(
      screen.getAllByText('Notifies in the app and by email at 50 %, 80 %, and 100 %', { exact: false }),
    ).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Set limit' })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull();
  });

  it('keeps the limits reachable when the period has no requests', async () => {
    renderAt(
      '/admin/usage?tab=limits',
      MANAGER,
      usageHandlers({ 'GET /usage/summary': jsonResponse(summary({ requests: 0, cost_total: '0' })) }),
    );
    expect(await screen.findAllByTestId('usage-limit')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Set limit' })).toBeInTheDocument();
  });

  it('reads amounts as the API takes them', () => {
    expect(parseAmount('250')).toBe('250');
    expect(parseAmount(' 99,50 ')).toBe('99.50');
    expect(parseAmount('1 000')).toBe('1000');
    expect(parseAmount('0.000001')).toBe('0.000001');
    expect(parseAmount('1000000000000')).toBe('1000000000000');
    expect(parseAmount('1000000000000.000001')).toBeNull();
    expect(parseAmount('0')).toBeNull();
    expect(parseAmount('0.0000001')).toBeNull();
    expect(parseAmount('-5')).toBeNull();
    expect(parseAmount('1e3')).toBeNull();
    expect(parseAmount('')).toBeNull();
    expect(plainAmount('1000.000000000000')).toBe('1000');
    expect(plainAmount('12.500000000000')).toBe('12.5');
  });
});

const EVENT = {
  id: 'e1',
  occurred_at: '2026-12-06T14:22:08Z',
  operation: 'chat_answer',
  status: 'succeeded',
  provider_id: OPENAI,
  provider_type: 'openai',
  model_id: 'gpt-5',
  user_id: ANNA,
  assistant_id: null,
  conversation_id: null,
  knowledge_base_id: null,
  document_id: null,
  input_tokens: 3420,
  cached_input_tokens: 0,
  cache_write_tokens: 0,
  output_tokens: 412,
  reasoning_tokens: 0,
  compute_ms: null,
  tokens_unknown: false,
  error_code: null,
  estimated_cost: '0.010100000000',
  price_id: 'p1',
};

describe('usage details', () => {
  it('lists the latest requests page by page', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=usage',
      ANALYST,
      usageHandlers({
        'GET /usage/events': (_init: RequestInit | undefined, request: Request) =>
          new URL(request.url).searchParams.get('cursor') === 'next-page'
            ? jsonResponse({ items: [{ ...EVENT, id: 'e3', model_id: 'gpt-5-mini' }], next_cursor: null })
            : jsonResponse({
                items: [
                  EVENT,
                  {
                    ...EVENT,
                    id: 'e2',
                    operation: 'document_embedding',
                    model_id: 'custom-embed-v2',
                    status: 'failed',
                    error_code: 'provider_timeout',
                    tokens_unknown: true,
                    input_tokens: null,
                    output_tokens: null,
                    estimated_cost: null,
                  },
                ],
                next_cursor: 'next-page',
              }),
      }),
    );
    const rows = await screen.findAllByTestId('usage-event');
    expect(rows[0]).toHaveTextContent('Chat answer');
    expect(rows[0]).toHaveTextContent('3,420 / 412');
    expect(rows[0]).toHaveTextContent('$0.0101');
    expect(rows[1]).toHaveTextContent('Timeout');
    expect(rows[1]).toHaveTextContent('Tokens unknown');
    expect(rows[1]).toHaveTextContent('No price');
    expect(screen.getByText(/Total tokens: 184,200/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => {
      expect(screen.getAllByTestId('usage-event')).toHaveLength(1);
    });
    expect(screen.getByTestId('usage-event')).toHaveTextContent('gpt-5-mini');
    const [first] = usageRequests(fetchMock, '/usage/events');
    expect(first?.searchParams.get('limit')).toBe('50');
  });

  it('counts the failed requests by code', async () => {
    const { fetchMock } = renderAt(
      '/admin/usage?tab=errors',
      ANALYST,
      usageHandlers({
        'GET /usage/breakdown': (_init: RequestInit | undefined, request: Request) => {
          const group = groupOf(request);
          if (group !== 'error_code') return jsonResponse(breakdown(group));
          return jsonResponse({
            ...breakdown(group),
            items: [
              {
                key: 'provider_timeout',
                label: null,
                other: false,
                totals: totals({ requests: 2 }),
                month_cost: '0',
                sparkline: [],
              },
              {
                key: 'provider_rate_limited',
                label: null,
                other: false,
                totals: totals({ requests: 1 }),
                month_cost: '0',
                sparkline: [],
              },
            ],
          });
        },
      }),
    );
    expect(await screen.findByRole('tab', { name: 'Errors 3' })).toBeInTheDocument();
    const rows = await screen.findAllByTestId('usage-error');
    expect(rows[0]).toHaveTextContent('Timeout2');
    expect(rows[1]).toHaveTextContent('Rate limited1');
    const request = usageRequests(fetchMock, '/usage/breakdown').find(
      (url) => url.searchParams.get('group_by') === 'error_code',
    );
    expect(request?.searchParams.get('status')).toBe('failed');
  });

  it('does not ask for errors when there are none', async () => {
    const { fetchMock } = renderAt(
      '/admin/usage?tab=errors',
      ANALYST,
      usageHandlers({ 'GET /usage/summary': jsonResponse(summary({ errors: 0 })) }),
    );
    expect(await screen.findByText('No failed requests in this period.')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Errors' })).toBeInTheDocument();
    expect(
      usageRequests(fetchMock, '/usage/breakdown').some(
        (url) => url.searchParams.get('group_by') === 'error_code',
      ),
    ).toBe(false);
  });

  it('shows the share served from the prompt cache', async () => {
    renderAt('/admin/usage?tab=caching', ANALYST, usageHandlers());
    const caching = await screen.findByTestId('usage-caching');
    expect(caching).toHaveTextContent('13.3 %'); // 20 000 of 150 000
    expect(caching).toHaveTextContent('≈ $0.10');
  });

  it('shows local models with compute time instead of money', async () => {
    const { fetchMock } = renderAt(
      '/admin/usage?tab=local',
      ANALYST,
      usageHandlers({
        'GET /usage/breakdown': (_init: RequestInit | undefined, request: Request) => {
          const url = new URL(request.url);
          if (url.searchParams.get('provider_type') !== 'ollama')
            return jsonResponse(breakdown(groupOf(request)));
          return jsonResponse({
            ...breakdown('model'),
            items: [
              {
                key: 'llama3.1:8b',
                label: null,
                other: false,
                totals: totals({
                  cost_total: '0',
                  compute_ms: 15_120_000,
                  input_tokens: 9_000_000,
                  output_tokens: 400_000,
                }),
                month_cost: '0',
                sparkline: [],
              },
            ],
          });
        },
      }),
    );
    const table = await screen.findByTestId('usage-local');
    expect(table).toHaveTextContent('llama3.1:8b');
    expect(table).toHaveTextContent('9.4M');
    expect(table).toHaveTextContent('4.2 hr');
    expect(table).toHaveTextContent('Free (local)');
    expect(
      usageRequests(fetchMock, '/usage/breakdown').some(
        (url) => url.searchParams.get('provider_type') === 'ollama',
      ),
    ).toBe(true);
  });

  it('explains how complete the numbers are', async () => {
    renderAt(
      '/admin/usage?tab=quality',
      ANALYST,
      usageHandlers({
        'GET /usage/summary': jsonResponse({
          ...summary(),
          completeness: {
            ...COMPLETENESS,
            tokens_unknown_share: 0.003,
            unpriced_token_share: 0.0125,
            billing: [
              {
                provider_id: OPENAI,
                scope: 'organization',
                status: 'failed',
                last_sync_at: null,
                data_complete_until: null,
                error_code: 'billing_key_invalid',
              },
            ],
          },
        }),
        'GET /usage/prices': jsonResponse({
          items: [],
          unpriced: [
            {
              provider_type: 'openai_compatible',
              model_id: 'custom-embed-v2',
              events: 4,
              input_tokens: 10,
              output_tokens: 0,
              last_seen_at: '2026-12-06T00:00:00Z',
            },
          ],
        }),
      }),
    );
    const rows = await screen.findAllByTestId('usage-quality');
    expect(rows[0]).toHaveTextContent('99.7 %');
    expect(rows[1]).toHaveTextContent('1.3 %');
    await waitFor(() => {
      expect(rows[2]).toHaveTextContent('custom-embed-v2');
    });
    expect(await screen.findByText('Billing of OpenAI — production does not sync')).toBeInTheDocument();
    expect(screen.getByText('The key is not an admin key')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Check the provider settings' })).toHaveAttribute(
      'href',
      `/admin/providers/${OPENAI}`,
    );
  });
});

const PRICE = {
  id: 'price-1',
  provider_type: 'openai',
  model_id: 'gpt-5',
  match: 'exact',
  min_prompt_tokens: 0,
  input_per_mtok: '1.250000000000',
  cached_input_per_mtok: '0.125000000000',
  cache_write_per_mtok: null,
  output_per_mtok: '10.000000000000',
  currency: 'USD',
  effective_from: '2026-01-01T00:00:00Z',
  effective_to: null,
  source: 'builtin',
};
const PRICES = {
  items: [
    PRICE,
    {
      ...PRICE,
      id: 'price-2',
      model_id: 'claude-haiku',
      provider_type: 'anthropic',
      match: 'prefix',
      min_prompt_tokens: 100000,
      source: 'admin',
    },
    {
      ...PRICE,
      id: 'price-3',
      provider_type: 'ollama',
      model_id: '',
      match: 'any',
      input_per_mtok: '0',
      cached_input_per_mtok: null,
      output_per_mtok: null,
    },
  ],
  unpriced: [
    {
      provider_type: 'openai_compatible',
      model_id: 'custom-embed-v2',
      events: 4,
      input_tokens: 10,
      output_tokens: 0,
      last_seen_at: '2026-12-06T00:00:00Z',
    },
  ],
};

describe('price list', () => {
  it('lists the prices, free local models and models without a price', async () => {
    renderAt(
      '/admin/usage?tab=prices',
      ANALYST,
      usageHandlers({ 'GET /usage/prices': jsonResponse(PRICES) }),
    );
    const rows = await screen.findAllByTestId('usage-price');
    // Sorted by provider type, then model.
    expect(rows[0]).toHaveTextContent('Anthropic');
    expect(rows[0]).toHaveTextContent('claude-haiku and its versions');
    expect(rows[0]).toHaveTextContent('prompts of 100,000 tokens or more');
    expect(rows[0]).toHaveTextContent('Set by you');
    expect(rows[1]).toHaveTextContent('Ollama');
    expect(rows[1]).toHaveTextContent('any model');
    expect(rows[1]).toHaveTextContent('Free (local)');
    expect(rows[2]).toHaveTextContent('gpt-5');
    expect(rows[2]).toHaveTextContent('$1.25');
    expect(rows[2]).toHaveTextContent('$0.125');
    expect(rows[2]).toHaveTextContent('$10.00');
    expect(rows[2]).toHaveTextContent('Built-in');
    expect(screen.getByTestId('unpriced-model')).toHaveTextContent('custom-embed-v2');
    // Changing prices needs providers.manage.
    expect(screen.queryByRole('button', { name: 'Add price' })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Edit the price/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Set price' })).toBeNull();
  });

  it('changes a price and sends every part, empty ones as input', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=prices',
      MANAGER,
      usageHandlers({
        'GET /usage/prices': jsonResponse(PRICES),
        'PATCH /usage/prices/price-1': jsonResponse(PRICE),
      }),
    );
    await user.click(await screen.findByRole('button', { name: 'Edit the price of gpt-5' }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit model price' });
    expect(within(dialog).getByTestId('price-model')).toHaveTextContent('gpt-5');
    const input = within(dialog).getByRole('textbox', { name: /^Input \/ 1M/ });
    expect(input).toHaveValue('1.25');
    await user.clear(input);
    await user.type(input, '1,5');
    await user.clear(within(dialog).getByRole('textbox', { name: /^Cached input/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Save price' }));
    expect(await bodyOf(fetchMock, 'PATCH', '/usage/prices/price-1')).toEqual({
      input_per_mtok: '1.5',
      cached_input_per_mtok: null,
      cache_write_per_mtok: null,
      output_per_mtok: '10',
    });
  });

  it('sets a price for a model seen without one', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=prices',
      MANAGER,
      usageHandlers({
        'GET /usage/prices': jsonResponse(PRICES),
        'POST /usage/prices': jsonResponse(PRICE, 201),
      }),
    );
    await user.click(await screen.findByRole('button', { name: 'Set a price for custom-embed-v2' }));
    const dialog = await screen.findByRole('dialog', { name: 'Model price' });
    await user.type(within(dialog).getByRole('textbox', { name: /^Input \/ 1M/ }), '0.02');
    await user.type(within(dialog).getByLabelText('Valid from (UTC)'), '2026-12-01');
    await user.click(within(dialog).getByRole('button', { name: 'Save price' }));
    expect(await bodyOf(fetchMock, 'POST', '/usage/prices')).toEqual({
      provider_type: 'openai_compatible',
      model_id: 'custom-embed-v2',
      match: 'exact',
      input_per_mtok: '0.02',
      cached_input_per_mtok: null,
      cache_write_per_mtok: null,
      output_per_mtok: null,
      effective_from: '2026-12-01T00:00:00Z',
    });
  });

  it('adds a price for any model of a provider type and checks the numbers first', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt(
      '/admin/usage?tab=prices',
      MANAGER,
      usageHandlers({
        'GET /usage/prices': jsonResponse(PRICES),
        'POST /usage/prices': problem(409, 'price_conflict'),
      }),
    );
    await user.click(await screen.findByRole('button', { name: 'Add price' }));
    const dialog = await screen.findByRole('dialog', { name: 'Model price' });
    await user.click(within(dialog).getByRole('button', { name: 'Save price' }));
    expect(within(dialog).getByText('Enter the model name as the provider reports it.')).toBeInTheDocument();
    expect(within(dialog).getAllByText(/Enter a price from 0 to 1,000,000/)).toHaveLength(1);
    await user.type(within(dialog).getByRole('textbox', { name: /^Output/ }), 'abc');
    await user.click(within(dialog).getByRole('button', { name: 'Save price' }));
    expect(within(dialog).getAllByText(/Enter a price from 0 to 1,000,000/)).toHaveLength(2);
    expect(fetchMock.mock.calls.map(requestOf).some((request) => request.method === 'POST')).toBe(false);

    await chooseOption(user, within(dialog).getByRole('combobox', { name: 'Provider' }), 'ollama');
    await chooseOption(user, within(dialog).getByRole('combobox', { name: 'Applies to' }), 'any');
    expect(within(dialog).queryByRole('textbox', { name: /^Model/ })).toBeNull();
    await user.type(within(dialog).getByRole('textbox', { name: /^Input \/ 1M/ }), '0');
    await user.clear(within(dialog).getByRole('textbox', { name: /^Output/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Save price' }));
    expect(await within(dialog).findByText(/already starts on or after this date/)).toBeInTheDocument();
    expect(await bodyOf(fetchMock, 'POST', '/usage/prices')).toMatchObject({
      provider_type: 'ollama',
      model_id: '',
      match: 'any',
      input_per_mtok: '0',
    });
  });

  it('recalculates past costs and follows the job', async () => {
    const user = userEvent.setup();
    const job = {
      id: 'job-1',
      type: 'usage',
      kind: 'cost_recalculation',
      period_from: '2026-11-07',
      period_to: '2026-12-06',
      events_updated: 0,
      error_code: null,
    };
    const { fetchMock } = renderAt(
      '/admin/usage?tab=prices',
      MANAGER,
      usageHandlers({
        'GET /usage/prices': jsonResponse(PRICES),
        'POST /usage/prices/recalculate': jsonResponse({ ...job, status: 'queued' }, 202),
        'GET /jobs/usage/job-1': jsonResponse({ ...job, status: 'succeeded', events_updated: 1520 }),
      }),
    );
    await user.click(await screen.findByRole('button', { name: 'Recalculate costs' }));
    const dialog = await screen.findByRole('dialog', { name: 'Recalculate past costs' });
    await user.click(within(dialog).getByRole('button', { name: 'Recalculate' }));
    expect(
      await within(dialog).findByText('Done: 1,520 requests repriced. The statistics show the new costs.'),
    ).toBeInTheDocument();
    const body = (await bodyOf(fetchMock, 'POST', '/usage/prices/recalculate')) as {
      from: string;
      to: string;
    };
    expect(body.from).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(body.to).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it('opens the price list from data quality', async () => {
    const user = userEvent.setup();
    const { router } = renderAt(
      '/admin/usage?tab=quality',
      MANAGER,
      usageHandlers({ 'GET /usage/prices': jsonResponse(PRICES) }),
    );
    await user.click(await screen.findByRole('button', { name: 'Set price' }));
    await waitFor(() => {
      expect(router.state.location.search).toBe('?tab=prices');
    });
    expect(await screen.findByTestId('unpriced-model')).toBeInTheDocument();
  });

  it('reads prices as the API takes them', () => {
    expect(parsePrice('0')).toBe('0');
    expect(parsePrice('1,25')).toBe('1.25');
    expect(parsePrice('1000000')).toBe('1000000');
    expect(parsePrice('1000000.000000')).toBe('1000000.000000');
    expect(parsePrice('1000000.5')).toBeNull();
    expect(parsePrice('0.0000001')).toBeNull();
    expect(parsePrice('-1')).toBeNull();
    expect(parsePrice('')).toBeNull();
  });
});

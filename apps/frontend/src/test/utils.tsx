import { render, screen, within, type RenderResult } from '@testing-library/react';
import type { UserEvent } from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { vi } from 'vitest';

import { AppProviders } from '../app/providers/AppProviders';
import { makeStore } from '../app/store/store';

export function renderWithProviders(ui: ReactElement): RenderResult {
  return render(<AppProviders store={makeStore()}>{ui}</AppProviders>);
}

export function jsonResponse(body: unknown, status = 200, contentType = 'application/json'): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': contentType } });
}

/** Replaces global fetch; each call gets the next response (or throws the next error). */
export function mockFetch(...responses: (Response | Error)[]) {
  const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => {
    const next = responses.length > 1 ? responses.shift() : responses[0];
    if (next === undefined) {
      return Promise.reject(new Error('mockFetch: no response configured'));
    }
    return next instanceof Error ? Promise.reject(next) : Promise.resolve(next.clone());
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export function requestUrl(call: unknown[]): string {
  const [input] = call;
  if (input instanceof Request) return input.url;
  if (input instanceof URL) return input.toString();
  return String(input);
}

const EMPTY_PAGE = new Response(JSON.stringify({ items: [], next_cursor: null, has_more: false }), {
  headers: { 'Content-Type': 'application/json' },
});

/**
 * An item of the account menu at the bottom of the sidebar, or null. The closed menu stays in the DOM but is
 * hidden, so its items have no accessible name: they are matched by text.
 */
export function accountMenuItem(name: string): HTMLElement | null {
  return (
    screen.queryAllByRole('menuitem', { hidden: true }).find((item) => item.textContent.trim() === name) ??
    null
  );
}

type Handler = Response | Error | ((init: RequestInit | undefined, request: Request) => Response | Error);

/**
 * Routes fetch calls by "METHOD /path" (path relative to the API base, e.g. "GET /auth/me").
 * Unmatched requests fail the test loudly. Returns the mock to inspect calls.
 */
export function mockApi(routes: Record<string, Handler>) {
  // Every signed-in page shows the sidebar with the user's chats and the notification bell.
  const handlers: Record<string, Handler> = {
    'GET /conversations': EMPTY_PAGE,
    'GET /me/notifications/unread-count': jsonResponse({ unread: 0 }),
    ...routes,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(String(input), init);
    const path = new URL(request.url).pathname.replace(/^\/api\/v1/, '');
    const key = `${request.method} ${path}`;
    const handler = handlers[key];
    if (handler === undefined) {
      return Promise.reject(new Error(`mockApi: unexpected request ${key}`));
    }
    const result = typeof handler === 'function' ? handler(init, request) : handler;
    return result instanceof Error ? Promise.reject(result) : Promise.resolve(result.clone());
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export function problem(status: number, code: string, extra: Record<string, unknown> = {}): Response {
  return jsonResponse(
    { type: 'about:blank', title: 'Error', status, code, correlation_id: 'req-1', ...extra },
    status,
    'application/problem+json',
  );
}

export function requestOf(call: unknown[]): Request {
  const [input, init] = call as [RequestInfo | URL, RequestInit | undefined];
  return input instanceof Request ? input : new Request(String(input), init);
}

export const SESSION = {
  user: {
    id: '0190a000-0000-7000-8000-000000000001',
    email: 'admin@example.com',
    display_name: 'First Admin',
  },
  roles: ['admin'],
  permissions: ['chat.use', 'settings.manage'],
  session: { expires_at: '2026-11-24T12:00:00Z', idle_expires_at: '2026-11-18T12:00:00Z' },
  csrf_token: 'csrf-token-from-server',
};

export const INITIALIZED = { status: 'initialized', web_setup_enabled: true };
export const UNINITIALIZED = { status: 'uninitialized', web_setup_enabled: true };

/** Everything in localStorage and sessionStorage, to assert that no session data was persisted. */
export function browserStorageDump(): string {
  const entries: string[] = [];
  for (const storage of [window.localStorage, window.sessionStorage]) {
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (key !== null) entries.push(`${key}=${storage.getItem(key) ?? ''}`);
    }
  }
  return entries.join('\n');
}

/** A session with the administration permissions of the `admin` role. */
export const ADMIN_SESSION = {
  ...SESSION,
  permissions: [
    'chat.use',
    'groups.manage',
    'groups.read',
    'roles.assign',
    'roles.read',
    'users.manage',
    'users.read',
  ],
};

export const MEMBER_SESSION = {
  ...SESSION,
  user: { id: '0190a000-0000-7000-8000-000000000002', email: 'member@example.com', display_name: 'Member' },
  roles: ['member'],
  permissions: ['chat.use'],
};

/**
 * Chooses an option of the design system's Select (`shared/components/Select`): opens the list and clicks the
 * option whose accessible name matches, or (for a string) whose value is exactly the string.
 */
export async function chooseOption(
  user: Pick<UserEvent, 'click'>,
  combobox: HTMLElement,
  option: string | RegExp,
) {
  if (combobox.getAttribute('aria-expanded') !== 'true') await user.click(combobox);
  const listbox = await screen.findByRole('listbox');
  const options = within(listbox).getAllByRole('option');
  const byName = within(listbox).queryAllByRole('option', { name: option })[0];
  const target =
    byName ??
    (typeof option === 'string' ? options.find((item) => item.dataset.value === option) : undefined);
  if (target === undefined) {
    throw new Error(
      `chooseOption: no option ${String(option)} in ${options.map((item) => item.textContent).join(', ')}`,
    );
  }
  await user.click(target);
}

/** The options a Select offers, by their visible label (opens and closes the list). */
export async function optionLabels(user: UserEvent, combobox: HTMLElement): Promise<string[]> {
  await user.click(combobox);
  const listbox = await screen.findByRole('listbox');
  const labels = within(listbox)
    .getAllByRole('option')
    .map((item) => item.textContent.trim());
  await user.keyboard('{Escape}');
  return labels;
}

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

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
  requestOf,
} from '../../test/utils';
import { PHONE_WIDTH, setViewportWidth } from '../../test/viewport';
import type { Conversation } from '../chat/chatApi';
import { groupConversations } from './conversationGroups';
import { readSidebarCollapsed } from './sidebarPreference';

const ASSISTANT = {
  id: '0190a000-0000-7000-8000-000000000201',
  name: 'HR helper',
  description: 'Vacations, policies, benefits',
  availability: { available: true, reason: null },
};
const ID_1 = '0190a000-0000-7000-8000-000000000301';
const ID_2 = '0190a000-0000-7000-8000-000000000302';

function conversation(id: string, title: string, lastMessageAt: string): Conversation {
  return {
    id,
    title,
    title_source: 'generated',
    assistant: { id: ASSISTANT.id, name: ASSISTANT.name, available: true },
    model_config_id: null,
    generating: false,
    created_at: lastMessageAt,
    updated_at: lastMessageAt,
    last_message_at: lastMessageAt,
  };
}

const page = (items: unknown[]) => jsonResponse({ items, next_cursor: null, has_more: false });
const now = new Date();
const CONVERSATIONS = [
  conversation(ID_1, 'Vacation rules', now.toISOString()),
  conversation(ID_2, 'VPN setup', '2020-01-01T10:00:00Z'),
];

function renderAt(
  path: string,
  handlers: Parameters<typeof mockApi>[0] = {},
  session: unknown = MEMBER_SESSION,
) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
    'GET /conversations': page(CONVERSATIONS),
    'GET /assistants': page([ASSISTANT]),
    [`GET /conversations/${ID_1}`]: jsonResponse(CONVERSATIONS[0]),
    [`GET /conversations/${ID_1}/messages`]: page([]),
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

function requests(fetchMock: ReturnType<typeof mockApi>, method: string, pathname: string): Request[] {
  return fetchMock.mock.calls
    .map((call) => requestOf(call))
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(pathname));
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('conversation groups', () => {
  it('groups chats by the day of the last message and keeps the order', () => {
    const at = new Date(2026, 11, 3, 15, 0);
    const iso = (day: number, hour = 9) => new Date(2026, 11, day, hour).toISOString();
    const groups = groupConversations(
      [
        conversation('a', 'A', iso(3, 14)),
        conversation('b', 'B', iso(3, 0)),
        conversation('c', 'C', iso(2)),
        conversation('d', 'D', new Date(2026, 10, 29).toISOString()),
        conversation('e', 'E', new Date(2026, 10, 10).toISOString()),
        conversation('f', 'F', '2019-01-01T00:00:00Z'),
        conversation('g', 'G', 'not a date'),
      ],
      at,
    );
    expect(groups.map((group) => [group.label, group.items.map((item) => item.id)])).toEqual([
      ['shell.group.today', ['a', 'b']],
      ['shell.group.yesterday', ['c']],
      ['shell.group.week', ['d']],
      ['shell.group.month', ['e']],
      ['shell.group.older', ['f', 'g']],
    ]);
  });

  it('returns no group for no chats', () => {
    expect(groupConversations([])).toEqual([]);
  });
});

describe('sidebar', () => {
  it('lists the chats by day and marks the open one', async () => {
    renderAt(`/chat/${ID_1}`);
    const chats = await screen.findByRole('navigation', { name: 'Chats' });
    await within(chats).findByText('Vacation rules');
    expect(within(chats).getByText('Today')).toBeInTheDocument();
    expect(within(chats).getByText('Older')).toBeInTheDocument();
    const links = within(chats).getAllByTestId('conversation-link');
    expect(links.map((link) => link.textContent)).toEqual(['Vacation rules', 'VPN setup']);
    expect(links[0]).toHaveAttribute('aria-current', 'page');
    expect(links[1]).not.toHaveAttribute('aria-current');
    expect(screen.getByRole('link', { name: 'New chat' })).toHaveAttribute('href', '/chat');
  });

  it('marks a chat whose answer is being written and reads the list again until it is done', async () => {
    let calls = 0;
    const { fetchMock } = renderAt(`/chat/${ID_1}`, {
      'GET /conversations': () => {
        calls += 1;
        // The answer is done by the second reading.
        return page([{ ...CONVERSATIONS[0], generating: calls === 1 }, CONVERSATIONS[1]]);
      },
    });
    const chats = await screen.findByRole('navigation', { name: 'Chats' });
    const indicator = await within(chats).findByTestId('conversation-generating');
    expect(indicator).toHaveTextContent('Answer is being written');
    // Only the chat being answered has it.
    expect(within(chats).getAllByTestId('conversation-generating')).toHaveLength(1);
    await waitFor(
      () => {
        expect(within(chats).queryByTestId('conversation-generating')).not.toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    const readings = requests(fetchMock, 'GET', '/conversations').length;
    expect(readings).toBeGreaterThanOrEqual(2);
    // Nothing is being written any more: the list is not read again.
    await new Promise((resolve) => setTimeout(resolve, 3500));
    expect(requests(fetchMock, 'GET', '/conversations')).toHaveLength(readings);
  }, 15000);

  it('shows an empty list calmly', async () => {
    renderAt('/chat', { 'GET /conversations': page([]) });
    expect(await screen.findByText('No previous chats yet.')).toBeInTheDocument();
  });

  it('shows when the chats cannot be loaded', async () => {
    renderAt('/chat', { 'GET /conversations': problem(500, 'internal_error') });
    expect(await screen.findByText('Cannot load chats')).toBeInTheDocument();
  });

  it('renames a chat from its menu', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/chat', {
      [`PATCH /conversations/${ID_2}`]: jsonResponse({ ...CONVERSATIONS[1], title: 'VPN on a Mac' }),
    });
    await user.click(await screen.findByRole('button', { name: 'Options for VPN setup' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Rename' }));
    const input = screen.getByRole('textbox', { name: 'Chat title' });
    await user.clear(input);
    await user.type(input, '  VPN on a Mac {Enter}');
    await waitFor(() => {
      expect(requests(fetchMock, 'PATCH', `/conversations/${ID_2}`)).toHaveLength(1);
    });
    const body = (await requests(fetchMock, 'PATCH', `/conversations/${ID_2}`)[0]?.json()) as unknown;
    expect(body).toEqual({ title: 'VPN on a Mac' });
  });

  it('does not rename with Escape or an empty title', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/chat');
    await user.click(await screen.findByRole('button', { name: 'Options for VPN setup' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Rename' }));
    await user.type(screen.getByRole('textbox', { name: 'Chat title' }), 'x{Escape}');
    expect(screen.queryByRole('textbox', { name: 'Chat title' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Options for VPN setup' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Rename' }));
    await user.clear(screen.getByRole('textbox', { name: 'Chat title' }));
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('textbox', { name: 'Chat title' })).toBeNull();
    expect(requests(fetchMock, 'PATCH', `/conversations/${ID_2}`)).toHaveLength(0);
  });

  it('deletes the open chat after confirmation and starts a new one', async () => {
    const user = userEvent.setup();
    const { fetchMock, router } = renderAt(`/chat/${ID_1}`, {
      [`DELETE /conversations/${ID_1}`]: () => new Response(null, { status: 204 }),
    });
    await user.click(await screen.findByRole('button', { name: 'Options for Vacation rules' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Delete' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('“Vacation rules” will be deleted for good.');
    expect(requests(fetchMock, 'DELETE', `/conversations/${ID_1}`)).toHaveLength(0);
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/chat');
    });
    expect(requests(fetchMock, 'DELETE', `/conversations/${ID_1}`)).toHaveLength(1);
  });

  it('keeps the dialog open with the error when deletion fails', async () => {
    const user = userEvent.setup();
    const { router } = renderAt(`/chat/${ID_1}`, {
      [`DELETE /conversations/${ID_2}`]: problem(404, 'not_found'),
    });
    await user.click(await screen.findByRole('button', { name: 'Options for VPN setup' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Delete' }));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }));
    expect(await within(dialog).findByText('Cannot delete')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/chat/${ID_1}`);
  });

  it('collapses to a rail and remembers only that in browser storage', async () => {
    const user = userEvent.setup();
    renderAt('/chat');
    await user.click(await screen.findByRole('button', { name: 'Collapse sidebar' }));
    expect(screen.queryByRole('navigation', { name: 'Chats' })).toBeNull();
    expect(screen.getByRole('link', { name: 'New chat' })).toBeInTheDocument();
    expect(screen.getByTestId('current-user')).toHaveAccessibleName('Account menu: Member');
    expect(readSidebarCollapsed()).toBe(true);
    const stored = browserStorageDump();
    expect(stored).toContain('plummy.ui.sidebar=collapsed');
    for (const value of [MEMBER_SESSION.csrf_token, ID_1, 'Vacation rules']) {
      expect(stored).not.toContain(value);
    }
    await user.click(screen.getByRole('button', { name: 'Expand sidebar' }));
    expect(await screen.findByRole('navigation', { name: 'Chats' })).toBeInTheDocument();
    expect(readSidebarCollapsed()).toBe(false);
  });

  it('starts expanded when browser storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(readSidebarCollapsed()).toBe(false);
  });

  it('slides in over the page on a phone', async () => {
    setViewportWidth(PHONE_WIDTH);
    const user = userEvent.setup();
    const { router } = renderAt(`/chat/${ID_1}`);
    expect(await screen.findByRole('textbox', { name: 'Message' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Chats' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Open menu' }));
    const chats = await screen.findByRole('navigation', { name: 'Chats' });
    expect(screen.getByTestId('current-user')).toBeInTheDocument();
    await user.click(await within(chats).findByText('VPN setup'));
    expect(router.state.location.pathname).toBe(`/chat/${ID_2}`);
    await waitFor(() => {
      expect(screen.queryByRole('navigation', { name: 'Chats' })).toBeNull();
    });
  });
});

describe('account menu', () => {
  it('offers the account and documents to a member, without administration', async () => {
    const user = userEvent.setup();
    const { router } = renderAt('/chat');
    await user.click(await screen.findByTestId('current-user'));
    expect(await screen.findByRole('menuitem', { name: 'My account' })).toHaveAttribute('href', '/account');
    expect(screen.getByRole('menuitem', { name: 'Documents' })).toHaveAttribute('href', '/knowledge-bases');
    expect(screen.getByRole('menuitem', { name: 'Sign out' })).toBeInTheDocument();
    expect(accountMenuItem('Settings')).toBeNull();
    await user.click(screen.getByRole('menuitem', { name: 'Documents' }));
    expect(router.state.location.pathname).toBe('/knowledge-bases');
  });

  it('switches the theme with three icon choices in one row, keeping the menu open', async () => {
    const user = userEvent.setup();
    renderAt('/chat');
    await user.click(await screen.findByTestId('current-user'));
    const theme = await screen.findByRole('group', { name: 'Theme' });
    const choices = within(theme).getAllByRole('menuitemradio');
    expect(choices.map((choice) => choice.getAttribute('aria-label'))).toEqual(['Light', 'Dark', 'System']);
    await user.click(within(theme).getByRole('menuitemradio', { name: 'Dark' }));
    expect(within(theme).getByRole('menuitemradio', { name: 'Dark' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(within(theme).getByRole('menuitemradio', { name: 'Light' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    // Nothing unfolds: the menu stays open with the same items.
    expect(screen.getByRole('menuitem', { name: /^Language/ })).toBeVisible();
  });

  it('reaches the theme choices with the arrow keys like other menu items', async () => {
    const user = userEvent.setup();
    renderAt('/chat');
    await user.click(await screen.findByTestId('current-user'));
    const language = await screen.findByRole('menuitem', { name: /^Language/ });
    language.focus();
    await user.keyboard('{ArrowDown}');
    expect(screen.getByRole('menuitemradio', { name: 'Light' })).toHaveFocus();
    await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');
    expect(screen.getByRole('menuitemradio', { name: 'System' })).toHaveAttribute('aria-checked', 'true');
  });

  it('chooses the language in a dialog with a search, not inside the menu', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/chat', {
      'PATCH /auth/me': jsonResponse({ ...MEMBER_SESSION, user: { ...MEMBER_SESSION.user, locale: 'ru' } }),
    });
    await user.click(await screen.findByTestId('current-user'));
    const language = await screen.findByRole('menuitem', { name: /^Language/ });
    // The current language, named in itself.
    expect(within(language).getByText('English')).toHaveAttribute('lang', 'en');
    expect(language).toHaveAttribute('aria-haspopup', 'dialog');
    await user.click(language);

    const dialog = await screen.findByRole('dialog', { name: 'Interface language' });
    const search = within(dialog).getByRole('searchbox', { name: 'Find a language' });
    expect(search).toHaveFocus();
    const languages = within(dialog).getByRole('radiogroup', { name: 'Language' });
    expect(within(languages).getByRole('radio', { name: 'English' })).toHaveAttribute('aria-checked', 'true');
    expect(within(languages).getByRole('radio', { name: 'Русский' })).toHaveAttribute('lang', 'ru');

    await user.type(search, 'xx');
    expect(within(dialog).getByTestId('language-no-match')).toHaveTextContent('No language matches');
    await user.clear(search);
    await user.type(search, 'рус');
    expect(within(dialog).queryByRole('radio', { name: 'English' })).toBeNull();
    await user.click(within(dialog).getByRole('radio', { name: 'Русский' }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    await waitFor(() => {
      expect(requests(fetchMock, 'PATCH', '/auth/me')).toHaveLength(1);
    });
  });

  it('offers all seventeen languages and finds them by tag', async () => {
    const user = userEvent.setup();
    renderAt('/chat');
    await user.click(await screen.findByTestId('current-user'));
    await user.click(await screen.findByRole('menuitem', { name: /^Language/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Interface language' });

    const tags = within(dialog)
      .getAllByRole('radio')
      .map((radio) => radio.getAttribute('lang'));
    expect(tags.sort()).toEqual([
      'ar',
      'de',
      'en',
      'es',
      'fr',
      'id',
      'it',
      'ja',
      'ko',
      'nl',
      'pl',
      'pt-BR',
      'ru',
      'tr',
      'uk',
      'zh-Hans',
      'zh-Hant',
    ]);

    await user.type(within(dialog).getByRole('searchbox', { name: 'Find a language' }), 'zh');
    expect(
      within(dialog)
        .getAllByRole('radio')
        .map((radio) => radio.getAttribute('lang')),
    ).toEqual(expect.arrayContaining(['zh-Hans', 'zh-Hant']));
    expect(within(dialog).getAllByRole('radio')).toHaveLength(2);
  });

  it('turns the whole page right to left in Arabic', async () => {
    const user = userEvent.setup();
    renderAt('/chat', {
      'PATCH /auth/me': jsonResponse({ ...MEMBER_SESSION, user: { ...MEMBER_SESSION.user, locale: 'ar' } }),
    });
    await user.click(await screen.findByTestId('current-user'));
    await user.click(await screen.findByRole('menuitem', { name: /^Language/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Interface language' });
    await user.click(within(dialog).getByRole('radio', { name: 'العربية' }));

    await waitFor(() => {
      expect(document.documentElement.dir).toBe('rtl');
    });
    expect(document.documentElement.lang).toBe('ar');
  });

  it('closes the language dialog with Escape without a change', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderAt('/chat');
    await user.click(await screen.findByTestId('current-user'));
    await user.click(await screen.findByRole('menuitem', { name: /^Language/ }));
    await screen.findByRole('dialog', { name: 'Interface language' });
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    expect(requests(fetchMock, 'PATCH', '/auth/me')).toHaveLength(0);
  });

  it('adds administration with an admin permission', async () => {
    renderAt('/chat', {}, ADMIN_SESSION);
    await screen.findByTestId('current-user');
    expect(accountMenuItem('Settings')).toHaveAttribute('href', '/admin');
  });

  it('lists only the administration sections the session may open', async () => {
    renderAt(
      '/admin',
      { 'GET /health/ready': jsonResponse({ status: 'ready' }) },
      { ...MEMBER_SESSION, permissions: ['chat.use', 'audit.read', 'providers.read'] },
    );
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/admin/audit');
    expect(screen.getByRole('link', { name: 'AI providers' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Embedding profiles' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Jobs' })).toBeNull();
  });

  it('says so when no administration section is allowed', async () => {
    renderAt('/admin', { 'GET /health/ready': jsonResponse({ status: 'ready' }) });
    expect(await screen.findByTestId('no-admin-sections')).toBeInTheDocument();
  });
});

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppProviders } from '../app/providers/AppProviders';
import { routes } from '../app/routes';
import { makeStore } from '../app/store/store';
import { CSRF_HEADER } from '../shared/api/baseApi';
import { INITIALIZED, jsonResponse, mockApi, problem, requestOf, SESSION, chooseOption } from '../test/utils';

const OIDC_CONFIG = { enabled: false, display_name: null, password_login_enabled: true };
const SESSIONS = { items: [] };

function setBrowserLanguages(languages: string[]) {
  vi.spyOn(navigator, 'languages', 'get').mockReturnValue(languages);
}

function renderAt(path: string, handlers: Parameters<typeof mockApi>[0]) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/oidc/config': jsonResponse(OIDC_CONFIG),
    'GET /health/ready': jsonResponse({ status: 'ready' }),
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

const signedOut = { 'GET /auth/me': problem(401, 'unauthenticated') };

function signedIn(locale: string | null) {
  return {
    'GET /auth/me': jsonResponse({ ...SESSION, user: { ...SESSION.user, locale } }),
    'GET /auth/sessions': jsonResponse(SESSIONS),
  };
}

function patches(fetchMock: ReturnType<typeof mockApi>): Request[] {
  return fetchMock.mock.calls.map(requestOf).filter((request) => request.method === 'PATCH');
}

afterEach(() => {
  vi.restoreAllMocks();
  document.documentElement.lang = '';
  document.documentElement.dir = '';
});

describe('interface language', () => {
  it('follows the browser languages before sign-in', async () => {
    setBrowserLanguages(['ru-RU', 'en-US']);
    renderAt('/login', signedOut);

    expect(await screen.findByRole('heading', { name: 'Вход' })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('ru');
  });

  it('falls back to English for a browser language without a catalog', async () => {
    setBrowserLanguages(['sv-SE', 'fi']);
    renderAt('/login', signedOut);

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('en');
  });

  it('picks Traditional Chinese for a browser in Taiwan', async () => {
    setBrowserLanguages(['zh-TW', 'en-US']);
    renderAt('/login', signedOut);

    await waitFor(() => {
      expect(document.documentElement.lang).toBe('zh-Hant');
    });
    expect(document.documentElement.dir).toBe('ltr');
  });

  it('mirrors the page for Arabic and back for English', async () => {
    setBrowserLanguages(['ar-EG']);
    const fetchMock = renderAt('/login', signedOut);

    await waitFor(() => {
      expect(document.documentElement.dir).toBe('rtl');
    });
    expect(document.documentElement.lang).toBe('ar');
    // The sign-in form is the Arabic one, not English text in a mirrored page.
    expect(screen.queryByRole('heading', { name: 'Sign in' })).toBeNull();

    await chooseOption(userEvent, screen.getByRole('combobox'), 'en');

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(document.documentElement.dir).toBe('ltr');
    expect(patches(fetchMock)).toHaveLength(0);
  });

  it('prefers the choice made in this browser to the browser languages', async () => {
    setBrowserLanguages(['en-US']);
    window.localStorage.setItem('plummy.locale', 'ru');
    renderAt('/login', signedOut);

    expect(await screen.findByRole('heading', { name: 'Вход' })).toBeInTheDocument();
  });

  it('switches on the sign-in page, remembers the choice in this browser only', async () => {
    setBrowserLanguages(['en-US']);
    const fetchMock = renderAt('/login', signedOut);
    await screen.findByRole('heading', { name: 'Sign in' });

    await chooseOption(userEvent, screen.getByRole('combobox', { name: 'Language' }), 'ru');

    expect(await screen.findByRole('heading', { name: 'Вход' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Войти' })).toBeInTheDocument();
    expect(window.localStorage.getItem('plummy.locale')).toBe('ru');
    expect(document.documentElement.lang).toBe('ru');
    expect(patches(fetchMock)).toHaveLength(0);
  });

  it("uses the signed-in user's language over the browser and this browser's choice", async () => {
    setBrowserLanguages(['en-US']);
    window.localStorage.setItem('plummy.locale', 'en');
    renderAt('/account', signedIn('ru'));

    expect(await screen.findByRole('heading', { name: 'Мой аккаунт' })).toBeInTheDocument();
  });

  it('saves the choice of a signed-in user on the server with the CSRF token', async () => {
    setBrowserLanguages(['en-US']);
    const fetchMock = renderAt('/account', {
      ...signedIn(null),
      'PATCH /auth/me': jsonResponse({ ...SESSION, user: { ...SESSION.user, locale: 'ru' } }),
    });
    await screen.findByRole('heading', { name: 'My account' });

    await chooseOption(userEvent, screen.getByRole('combobox', { name: 'Language' }), 'ru');

    expect(await screen.findByRole('heading', { name: 'Мой аккаунт' })).toBeInTheDocument();
    await waitFor(() => {
      expect(patches(fetchMock)).toHaveLength(1);
    });
    const [patch] = patches(fetchMock);
    expect(await patch?.json()).toEqual({ locale: 'ru' });
    expect(patch?.headers.get(CSRF_HEADER)).toBe(SESSION.csrf_token);
    expect(window.localStorage.getItem('plummy.locale')).toBe('ru');
  });

  it('puts the language back and says so when the server refuses it', async () => {
    setBrowserLanguages(['en-US']);
    renderAt('/account', {
      ...signedIn('en'),
      'PATCH /auth/me': problem(500, 'internal_error'),
    });
    await screen.findByRole('heading', { name: 'My account' });

    await chooseOption(userEvent, screen.getByRole('combobox', { name: 'Language' }), 'ru');

    // The previous language is back, and the notice is in it.
    expect(await screen.findByText('The language could not be saved on the server.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'My account' })).toBeInTheDocument();
  });
});

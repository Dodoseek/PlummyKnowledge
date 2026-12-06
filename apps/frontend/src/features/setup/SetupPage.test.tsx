import { render, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { selectCsrfToken } from '../../shared/auth/csrfSlice';
import {
  browserStorageDump,
  INITIALIZED,
  jsonResponse,
  mockApi,
  problem,
  requestOf,
  SESSION,
  UNINITIALIZED,
  chooseOption,
} from '../../test/utils';
import type { MailSettings } from '../mail/mailTypes';
import type { WizardState } from './setupApi';

const TOKEN = 'bootstrap-token-from-the-link';
const PASSWORD = 'correct horse battery staple';

const NO_MAIL: MailSettings = {
  source: null,
  configured: false,
  public_url_configured: true,
  host: null,
  port: null,
  security: null,
  sender: null,
  username: null,
  password_configured: false,
  provider: null,
  verified_at: null,
};

const SAVED_MAIL: MailSettings = {
  ...NO_MAIL,
  source: 'database',
  configured: true,
  host: 'smtp.yandex.ru',
  port: 465,
  security: 'tls',
  sender: 'kb@example.com',
  username: 'kb@example.com',
  password_configured: true,
  provider: 'yandex',
};

function wizard(overrides: Partial<WizardState> = {}): WizardState {
  return {
    step: 'organization',
    organization_name: null,
    public_url: 'https://kb.example.com',
    secrets_configured: true,
    mail: NO_MAIL,
    mail_verified: false,
    administrator: null,
    code: { delivery: null, expires_at: null, attempts_left: 0, resend_available_at: null },
    ...overrides,
  };
}

const AT_MAIL = wizard({ step: 'mail', organization_name: 'Acme' });
const MAIL_SAVED = wizard({ step: 'mail', organization_name: 'Acme', mail: SAVED_MAIL });
const MAIL_VERIFIED = wizard({
  step: 'administrator',
  organization_name: 'Acme',
  mail: { ...SAVED_MAIL, verified_at: '2026-12-04T10:00:00Z' },
  mail_verified: true,
});
const CODE_SENT = wizard({
  ...MAIL_VERIFIED,
  step: 'verification',
  administrator: { email: 'owner@example.com', display_name: 'Owner', locale: null },
  code: {
    delivery: 'sent',
    expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
    attempts_left: 5,
    resend_available_at: new Date(Date.now() - 1000).toISOString(),
  },
});

function renderSetup(path = '/setup') {
  const store = makeStore();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  // StrictMode as in main.tsx: it runs state initializers twice, which once lost the token of the link.
  render(
    <StrictMode>
      <AppProviders store={store}>
        <RouterProvider router={router} />
      </AppProviders>
    </StrictMode>,
  );
  return { router, store };
}

async function bodyOf(fetchMock: ReturnType<typeof mockApi>, method: string, path: string): Promise<unknown> {
  const request = fetchMock.mock.calls
    .map(requestOf)
    .filter((r) => r.method === method && new URL(r.url).pathname.endsWith(path))
    .at(-1);
  expect(request).toBeDefined();
  return request!.json();
}

describe('SetupPage (wizard)', () => {
  it('walks through every step from the CLI link and opens the app', async () => {
    let state = wizard();
    let initialized = false;
    const fetchMock = mockApi({
      'GET /setup/status': () => jsonResponse(initialized ? INITIALIZED : UNINITIALIZED),
      'POST /setup/wizard': () => jsonResponse(state),
      'PUT /setup/organization': () => jsonResponse((state = AT_MAIL)),
      'PUT /setup/mail': () => jsonResponse((state = MAIL_SAVED)),
      'POST /setup/mail/test': () => jsonResponse((state = MAIL_VERIFIED)),
      'PUT /setup/administrator': () => jsonResponse((state = CODE_SENT)),
      'POST /setup/complete': () => {
        initialized = true;
        return jsonResponse(SESSION, 201);
      },
      'GET /auth/me': jsonResponse(SESSION),
      'GET /assistants': jsonResponse({ items: [], next_cursor: null, has_more: false }),
    });
    const { router, store } = renderSetup(`/setup#token=${TOKEN}`);

    // The token is taken from the link and removed from the address bar at once; a new wizard starts with the
    // language.
    expect(await screen.findByRole('radio', { name: 'English' })).toBeChecked();
    expect(router.state.location.hash).toBe('');
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await userEvent.type(await screen.findByLabelText(/Organization name/), 'Acme');
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));

    // Mail: the preset fills the server; every field stays editable.
    await chooseOption(userEvent, await screen.findByLabelText(/Mail provider/), 'yandex');
    expect(screen.getByLabelText(/SMTP server/)).toHaveValue('smtp.yandex.ru');
    expect(screen.getByLabelText(/Port/)).toHaveValue('465');
    expect(screen.getByText(/app password for mail/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/From address/), 'kb@example.com');
    await userEvent.type(screen.getByLabelText(/^Account/), 'kb@example.com');
    await userEvent.type(screen.getByLabelText(/^Password/), 'relay-secret');
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Save mail settings' }));

    // The test message is required before going on.
    await userEvent.type(await screen.findByLabelText(/Send a test message to/), 'me@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send test message' }));
    expect(await screen.findByText(/Test message sent/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));

    // Administrator.
    await userEvent.type(await screen.findByLabelText(/Administrator email/), 'owner@example.com');
    await userEvent.type(screen.getByLabelText(/^Name/), 'Owner');
    await userEvent.type(screen.getByLabelText(/^Password/), PASSWORD);
    await userEvent.type(screen.getByLabelText(/Repeat password/), PASSWORD);
    await userEvent.click(screen.getByRole('button', { name: 'Send confirmation code' }));

    // Code.
    expect(await screen.findByText(/sent to owner@example.com/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Confirmation code/), '042137');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and finish' }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/chat');
    });
    expect(await bodyOf(fetchMock, 'PUT', '/setup/organization')).toEqual({
      bootstrap_token: TOKEN,
      name: 'Acme',
    });
    expect(await bodyOf(fetchMock, 'PUT', '/setup/mail')).toEqual({
      bootstrap_token: TOKEN,
      host: 'smtp.yandex.ru',
      port: 465,
      security: 'tls',
      sender: 'kb@example.com',
      username: 'kb@example.com',
      password: 'relay-secret',
      provider: 'yandex',
    });
    expect(await bodyOf(fetchMock, 'POST', '/setup/mail/test')).toEqual({
      bootstrap_token: TOKEN,
      send_to: 'me@example.com',
      locale: 'en',
    });
    expect(await bodyOf(fetchMock, 'PUT', '/setup/administrator')).toEqual({
      bootstrap_token: TOKEN,
      email: 'owner@example.com',
      display_name: 'Owner',
      password: PASSWORD,
      locale: 'en',
    });
    expect(await bodyOf(fetchMock, 'POST', '/setup/complete')).toEqual({
      bootstrap_token: TOKEN,
      code: '042137',
    });
    expect(selectCsrfToken(store.getState())).toBe(SESSION.csrf_token);
    // Neither the token nor a password is kept in browser storage.
    for (const secret of [TOKEN, PASSWORD, 'relay-secret', SESSION.csrf_token]) {
      expect(browserStorageDump()).not.toContain(secret);
    }
  }, 20_000);

  it('asks for the token without a link and explains an invalid one', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': problem(403, 'setup_token_invalid'),
    });
    renderSetup();
    await userEvent.click(await screen.findByRole('button', { name: 'Start' }));
    expect(screen.getByText('Enter the setup token from the server.')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Setup token/), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: 'Start' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('setup init-token --rotate');
    expect(screen.getByLabelText(/Setup token/)).toBeInTheDocument();
  });

  it('sends the language picked in the wizard with the test message and the administrator', async () => {
    let state = MAIL_SAVED;
    const fetchMock = mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': () => jsonResponse(state),
      'POST /setup/mail/test': () => jsonResponse((state = MAIL_VERIFIED)),
      'PUT /setup/administrator': () => jsonResponse((state = CODE_SENT)),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    // A resumed wizard opens on its step; the language step stays reachable.
    await screen.findByLabelText(/Send a test message to/);
    await userEvent.click(screen.getByText('Language', { selector: '.chakra-step__title' }));
    await userEvent.click(await screen.findByRole('radio', { name: 'Русский' }));
    expect(await screen.findByRole('heading', { name: 'Язык', level: 2 })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('ru');
    await userEvent.click(screen.getByRole('button', { name: 'Далее' }));

    await userEvent.type(await screen.findByLabelText(/Отправить тестовое письмо на/), 'me@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Отправить тестовое письмо' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Далее' }));
    await userEvent.type(await screen.findByLabelText(/Email администратора/), 'owner@example.com');
    await userEvent.type(screen.getByLabelText(/^Имя/), 'Owner');
    await userEvent.type(screen.getByLabelText(/^Пароль/), PASSWORD);
    await userEvent.type(screen.getByLabelText(/Повторите пароль/), PASSWORD);
    await userEvent.click(screen.getByRole('button', { name: 'Отправить код подтверждения' }));
    await screen.findByText(/owner@example.com/);

    expect(await bodyOf(fetchMock, 'POST', '/setup/mail/test')).toMatchObject({ locale: 'ru' });
    expect(await bodyOf(fetchMock, 'PUT', '/setup/administrator')).toMatchObject({ locale: 'ru' });
  }, 20_000);

  it('resumes at the current step', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': jsonResponse(MAIL_VERIFIED),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    expect(await screen.findByLabelText(/Administrator email/)).toBeInTheDocument();
  });

  it('explains why the test message failed and keeps Next disabled', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': jsonResponse(MAIL_SAVED),
      'POST /setup/mail/test': problem(502, 'mail_test_failed', { reason: 'auth_failed', smtp_code: '535' }),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    await userEvent.type(await screen.findByLabelText(/Send a test message to/), 'me@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send test message' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/refused the account or password.*SMTP 535/);
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
  });

  it('shows server-side mail field errors next to the field', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': jsonResponse(MAIL_SAVED),
      'PUT /setup/mail': problem(422, 'validation_error', {
        errors: [{ field: 'body.password', code: 'password_required', message: 'Enter the password.' }],
      }),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    const host = await screen.findByLabelText(/SMTP server/);
    await userEvent.clear(host);
    await userEvent.type(host, 'smtp.other.example');
    await userEvent.click(screen.getByRole('button', { name: 'Save mail settings' }));
    expect(await screen.findByText(/it is needed for a new server or account/)).toBeInTheDocument();
  });

  it('shows the server configuration instead of the form', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': jsonResponse(
        wizard({ step: 'mail', organization_name: 'Acme', mail: { ...SAVED_MAIL, source: 'server' } }),
      ),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    expect(await screen.findByText(/set in the server configuration/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Mail provider/)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Send a test message to/)).toBeInTheDocument();
  });

  it('counts down the attempts of a wrong code', async () => {
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': jsonResponse(CODE_SENT),
      'POST /setup/complete': problem(400, 'setup_code_invalid', { attempts_left: '3' }),
    });
    renderSetup(`/setup#token=${TOKEN}`);
    await userEvent.type(await screen.findByLabelText(/Confirmation code/), '123');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and finish' }));
    expect(screen.getByText('Enter the 6 digits from the message.')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Confirmation code/), '456');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and finish' }));
    expect(await screen.findByText('Wrong code. 3 attempts left.')).toBeInTheDocument();
  });

  it('follows the delivery of the code', async () => {
    let calls = 0;
    mockApi({
      'GET /setup/status': jsonResponse(UNINITIALIZED),
      'POST /setup/wizard': () => {
        calls += 1;
        return jsonResponse(
          calls === 1 ? { ...CODE_SENT, code: { ...CODE_SENT.code, delivery: 'pending' } } : CODE_SENT,
        );
      },
    });
    renderSetup(`/setup#token=${TOKEN}`);
    expect(await screen.findByText('Sending the code…')).toBeInTheDocument();
    await waitFor(
      () => {
        expect(screen.queryByText('Sending the code…')).not.toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it('offers sign-in when someone else completed setup first', async () => {
    let completedElsewhere = false;
    mockApi({
      'GET /setup/status': () => jsonResponse(completedElsewhere ? INITIALIZED : UNINITIALIZED),
      'POST /setup/wizard': () => {
        completedElsewhere = true;
        return problem(409, 'setup_already_completed');
      },
      'GET /auth/me': problem(401, 'unauthenticated'),
    });
    const { router } = renderSetup(`/setup#token=${TOKEN}`);
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('tells the operator to use the CLI when web setup is disabled', async () => {
    mockApi({ 'GET /setup/status': jsonResponse({ status: 'uninitialized', web_setup_enabled: false }) });
    renderSetup();
    expect(await screen.findByText(/admin create/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Start' })).not.toBeInTheDocument();
  });
});

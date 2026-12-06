import { render, screen, within } from '@testing-library/react';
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
  chooseOption,
} from '../../test/utils';

const MAIL_ADMIN = { ...ADMIN_SESSION, permissions: [...ADMIN_SESSION.permissions, 'system.mail.manage'] };
const ADMIN_PASSWORD = 'administrator passphrase';
const RELAY_PASSWORD = 'relay app password';

const STORED: Record<string, unknown> = {
  source: 'database',
  configured: true,
  public_url_configured: true,
  host: 'smtp.yandex.ru',
  port: 465,
  security: 'tls',
  sender: 'PlummyKnowledge <kb@example.test>',
  username: 'kb@example.test',
  password_configured: true,
  provider: 'yandex',
  verified_at: null,
};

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

const requests = (fetchMock: ReturnType<typeof mockApi>, method: string, suffix: string) =>
  fetchMock.mock.calls
    .map(requestOf)
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(suffix));

describe('mail settings page', () => {
  it('is hidden from users without system.mail.manage and requests nothing', async () => {
    const fetchMock = renderAt('/admin/mail', MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(requests(fetchMock, 'GET', '/mail/settings')).toHaveLength(0);
  });

  it('lists the section in Settings only with the permission', async () => {
    renderAt('/admin', MAIL_ADMIN, { 'GET /mail/settings': jsonResponse(STORED) });
    expect(await screen.findByRole('link', { name: /Mail/ })).toHaveAttribute('href', '/admin/mail');
    expect(accountMenuItem('Settings')).toHaveAttribute('href', '/admin');
  });

  it('saves the relay with the administrator password and the CSRF token, without storing secrets', async () => {
    const fetchMock = renderAt('/admin/mail', MAIL_ADMIN, {
      'GET /mail/settings': jsonResponse(STORED),
      'PUT /mail/settings': jsonResponse({
        ...STORED,
        host: 'smtp.gmail.com',
        port: 587,
        security: 'starttls',
      }),
    });
    const host = await screen.findByLabelText(/^SMTP server/);
    expect(host).toHaveValue('smtp.yandex.ru');
    expect(screen.getByLabelText(/^Password$/)).toHaveAttribute('placeholder');

    await chooseOption(userEvent, screen.getByLabelText(/^Mail provider/), 'gmail');
    expect(host).toHaveValue('smtp.gmail.com');
    await userEvent.type(screen.getByLabelText(/^Password$/), RELAY_PASSWORD);
    await userEvent.type(screen.getByLabelText(/^Current password/), ADMIN_PASSWORD);
    await userEvent.click(screen.getByRole('button', { name: 'Save mail settings' }));

    expect(await screen.findByText(/Mail settings saved/)).toBeInTheDocument();
    const [request] = requests(fetchMock, 'PUT', '/mail/settings');
    expect(request!.headers.get(CSRF_HEADER)).toBe('csrf-token-from-server');
    expect(await request!.json()).toEqual({
      host: 'smtp.gmail.com',
      port: 587,
      security: 'starttls',
      sender: 'PlummyKnowledge <kb@example.test>',
      username: 'kb@example.test',
      password: RELAY_PASSWORD,
      provider: 'gmail',
      current_password: ADMIN_PASSWORD,
    });
    expect(screen.getByLabelText(/^Current password/)).toHaveValue('');
    expect(browserStorageDump()).not.toContain(RELAY_PASSWORD);
    expect(browserStorageDump()).not.toContain(ADMIN_PASSWORD);
  });

  it('asks for the administrator password before sending anything', async () => {
    const fetchMock = renderAt('/admin/mail', MAIL_ADMIN, { 'GET /mail/settings': jsonResponse(STORED) });
    await userEvent.click(await screen.findByRole('button', { name: 'Save mail settings' }));
    expect(await screen.findByText('Enter your current password.')).toBeInTheDocument();
    expect(requests(fetchMock, 'PUT', '/mail/settings')).toHaveLength(0);
  });

  it('shows the wrong administrator password and the missing relay password from the server', async () => {
    let call = 0;
    renderAt('/admin/mail', MAIL_ADMIN, {
      'GET /mail/settings': jsonResponse(STORED),
      'PUT /mail/settings': () => {
        call += 1;
        const [field, code] =
          call === 1
            ? ['body.current_password', 'invalid_current_password']
            : ['body.password', 'password_required'];
        return problem(422, 'validation_error', { errors: [{ field, code, message: 'x' }] });
      },
    });
    await userEvent.type(await screen.findByLabelText(/^Current password/), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: 'Save mail settings' }));
    expect(await screen.findByText('The current password is incorrect.')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Save mail settings' }));
    expect(await screen.findByText(/Enter the password: it is needed/)).toBeInTheDocument();
  });

  it('shows server-managed mail read-only and still offers the test message', async () => {
    renderAt('/admin/mail', MAIL_ADMIN, {
      'GET /mail/settings': jsonResponse({ ...STORED, source: 'server', provider: null }),
    });
    expect(await screen.findByText(/set in the server configuration \(SMTP_\*\)/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save mail settings' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Send test message' })).toBeInTheDocument();
  });

  it('warns about a missing PUBLIC_URL and hides the test until mail is set', async () => {
    renderAt('/admin/mail', MAIL_ADMIN, {
      'GET /mail/settings': jsonResponse({
        ...STORED,
        source: null,
        configured: false,
        public_url_configured: false,
        host: null,
        port: null,
        security: null,
        sender: null,
        username: null,
        password_configured: false,
        provider: null,
      }),
    });
    expect(await screen.findByText(/PUBLIC_URL is not set/)).toBeInTheDocument();
    expect(screen.getByText('Save the mail settings first.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Send test message' })).toBeNull();
  });

  it('sends a test message to the administrator and explains a refused one', async () => {
    let call = 0;
    let current = STORED;
    const fetchMock = renderAt('/admin/mail', MAIL_ADMIN, {
      'GET /mail/settings': () => jsonResponse(current),
      'POST /mail/test': () => {
        call += 1;
        if (call === 1) return problem(502, 'mail_test_failed', { reason: 'auth_failed', smtp_code: '535' });
        current = { ...STORED, verified_at: '2026-12-04T10:00:00Z' };
        return jsonResponse(current);
      },
    });
    const sendTo = await screen.findByLabelText(/^Send a test message to/);
    expect(sendTo).toHaveValue('admin@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send test message' }));
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText(/refused the account or password.*\(SMTP 535\)/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Send test message' }));
    expect(await screen.findByText(/Test message sent/)).toBeInTheDocument();
    const sent = requests(fetchMock, 'POST', '/mail/test');
    expect(await sent[1]!.json()).toEqual({ send_to: 'admin@example.com' });
  });
});

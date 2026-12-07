import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { CSRF_HEADER } from '../../shared/api/baseApi';
import {
  ADMIN_SESSION,
  browserStorageDump,
  INITIALIZED,
  jsonResponse,
  MEMBER_SESSION,
  mockApi,
  problem,
  requestOf,
} from '../../test/utils';

const CONNECTORS_ADMIN = {
  ...ADMIN_SESSION,
  permissions: [...ADMIN_SESSION.permissions, 'system.connectors.manage'],
};
const ADMIN_PASSWORD = 'administrator passphrase';
const CLIENT_SECRET = 'GOCSPX-client-secret-value';
const REDIRECT = 'https://kb.example.test/api/v1/data-sources/oauth/callback';

const empty = (type: 'google_drive' | 'microsoft_365' | 'yandex_disk') => ({
  type,
  source: null,
  configured: false,
  client_id: null,
  tenant_id: null,
  client_secret_configured: false,
  redirect_uri: REDIRECT,
  public_url_configured: true,
  updated_at: null,
});

const GOOGLE_STORED = {
  ...empty('google_drive'),
  source: 'database',
  configured: true,
  client_id: '123-abc.apps.googleusercontent.com',
  client_secret_configured: true,
  updated_at: '2026-12-06T10:00:00Z',
};

function renderAt(path: string, session: unknown, handlers: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': jsonResponse(session),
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

const requests = (fetchMock: ReturnType<typeof mockApi>, method: string, suffix: string) =>
  fetchMock.mock.calls
    .map(requestOf)
    .filter((request) => request.method === method && new URL(request.url).pathname.endsWith(suffix));

describe('external sources settings page', () => {
  it('is hidden from users without system.connectors.manage and requests nothing', async () => {
    const fetchMock = renderAt('/admin/connectors', MEMBER_SESSION);
    expect(await screen.findByText(/do not have permission to view this page/)).toBeInTheDocument();
    expect(requests(fetchMock, 'GET', '/connectors')).toHaveLength(0);
  });

  it('is listed in Settings only with the permission', async () => {
    renderAt('/admin', CONNECTORS_ADMIN);
    expect(await screen.findByRole('link', { name: 'External sources' })).toHaveAttribute(
      'href',
      '/admin/connectors',
    );
  });

  it('shows the redirect URI and the steps for each provider', async () => {
    renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({ items: [empty('google_drive'), empty('microsoft_365')] }),
    });
    const google = await screen.findByTestId('connector-google_drive');
    expect(within(google).getByText('Not configured')).toBeInTheDocument();
    expect(within(google).getByTestId('redirect-uri')).toHaveTextContent(REDIRECT);
    expect(within(google).getByText(/enable the Google Drive API/)).toBeInTheDocument();
    const microsoft = screen.getByTestId('connector-microsoft_365');
    expect(within(microsoft).getByRole('textbox', { name: /Directory \(tenant\) ID/ })).toBeInTheDocument();
    expect(within(microsoft).getByText(/Files\.Read\.All, Sites\.Read\.All/)).toBeInTheDocument();
  });

  it('shows the Yandex Disk card with its steps and without a tenant field', async () => {
    // Yandex API-access apps have a fixed redirect to Yandex's own code page (ADR-040 §1a).
    const codePage = 'https://oauth.yandex.ru/verification_code';
    renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({
        items: [
          empty('google_drive'),
          empty('microsoft_365'),
          { ...empty('yandex_disk'), redirect_uri: codePage },
        ],
      }),
    });
    const yandex = await screen.findByTestId('connector-yandex_disk');
    expect(within(yandex).getByText('Not configured')).toBeInTheDocument();
    expect(within(yandex).getByTestId('redirect-uri')).toHaveTextContent(codePage);
    expect(within(yandex).getByText(/For API access or debugging/)).toBeInTheDocument();
    expect(within(yandex).getByText(/leave it as it is/)).toBeInTheDocument();
    expect(within(yandex).getByText(/cloud_api:disk\.read/)).toBeInTheDocument();
    expect(within(yandex).queryByRole('textbox', { name: /tenant/i })).toBeNull();
  });

  it('saves a Yandex Disk client without a tenant', async () => {
    const user = userEvent.setup();
    const stored = {
      ...empty('yandex_disk'),
      source: 'database',
      configured: true,
      client_id: '0123456789abcdef0123456789abcdef',
      client_secret_configured: true,
      updated_at: '2026-12-07T10:00:00Z',
    };
    const fetchMock = renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({
        items: [empty('google_drive'), empty('microsoft_365'), empty('yandex_disk')],
      }),
      'PUT /connectors/yandex_disk': jsonResponse(stored),
    });
    const yandex = await screen.findByTestId('connector-yandex_disk');
    await user.type(
      within(yandex).getByRole('textbox', { name: /Client ID/ }),
      '0123456789abcdef0123456789abcdef',
    );
    await user.type(within(yandex).getByLabelText(/Client secret/), CLIENT_SECRET);
    await user.type(within(yandex).getByLabelText(/Current password/), ADMIN_PASSWORD);
    await user.click(within(yandex).getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      expect(requests(fetchMock, 'PUT', '/connectors/yandex_disk')).toHaveLength(1);
    });
    expect(await requests(fetchMock, 'PUT', '/connectors/yandex_disk')[0]!.json()).toEqual({
      client_id: '0123456789abcdef0123456789abcdef',
      client_secret: CLIENT_SECRET,
      current_password: ADMIN_PASSWORD,
    });
  });

  it('saves a client with the administrator password and the CSRF token, without storing secrets', async () => {
    const user = userEvent.setup();
    const fetchMock = renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({ items: [empty('google_drive'), empty('microsoft_365')] }),
      'PUT /connectors/google_drive': jsonResponse(GOOGLE_STORED),
    });
    const google = await screen.findByTestId('connector-google_drive');
    await user.type(
      within(google).getByRole('textbox', { name: /Client ID/ }),
      '123-abc.apps.googleusercontent.com',
    );
    await user.type(within(google).getByLabelText(/Client secret/), CLIENT_SECRET);
    await user.type(within(google).getByLabelText(/Current password/), ADMIN_PASSWORD);
    await user.click(within(google).getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(requests(fetchMock, 'PUT', '/connectors/google_drive')).toHaveLength(1);
    });
    const request = requests(fetchMock, 'PUT', '/connectors/google_drive')[0]!;
    expect(request.headers.get(CSRF_HEADER)).not.toBeNull();
    expect(await request.json()).toEqual({
      client_id: '123-abc.apps.googleusercontent.com',
      client_secret: CLIENT_SECRET,
      current_password: ADMIN_PASSWORD,
    });
    expect(browserStorageDump()).not.toContain(CLIENT_SECRET);
    expect(browserStorageDump()).not.toContain(ADMIN_PASSWORD);
  });

  it('asks for the secret and the password before sending anything', async () => {
    const user = userEvent.setup();
    const fetchMock = renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({ items: [empty('google_drive'), empty('microsoft_365')] }),
    });
    const google = await screen.findByTestId('connector-google_drive');
    await user.type(within(google).getByRole('textbox', { name: /Client ID/ }), 'client');
    await user.click(within(google).getByRole('button', { name: 'Save' }));
    expect(await within(google).findByText('Enter the client secret.')).toBeInTheDocument();
    expect(within(google).getByText('Enter your current password.')).toBeInTheDocument();
    expect(requests(fetchMock, 'PUT', '/connectors/google_drive')).toHaveLength(0);
  });

  it('keeps the stored secret for the same client and shows field errors from the server', async () => {
    const user = userEvent.setup();
    const fetchMock = renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({ items: [GOOGLE_STORED, empty('microsoft_365')] }),
      'PUT /connectors/microsoft_365': problem(422, 'validation_error', {
        errors: [{ field: 'body.tenant_id', code: 'invalid_tenant', message: 'bad tenant' }],
      }),
      'PUT /connectors/google_drive': jsonResponse(GOOGLE_STORED),
    });
    const google = await screen.findByTestId('connector-google_drive');
    expect(within(google).getByText('Configured')).toBeInTheDocument();
    await user.type(within(google).getByLabelText(/Current password/), ADMIN_PASSWORD);
    await user.click(within(google).getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      expect(requests(fetchMock, 'PUT', '/connectors/google_drive')).toHaveLength(1);
    });
    expect(await requests(fetchMock, 'PUT', '/connectors/google_drive')[0]!.json()).toEqual({
      client_id: '123-abc.apps.googleusercontent.com',
      current_password: ADMIN_PASSWORD,
    });

    const microsoft = screen.getByTestId('connector-microsoft_365');
    await user.type(within(microsoft).getByRole('textbox', { name: /Client ID/ }), 'app-id');
    await user.type(within(microsoft).getByRole('textbox', { name: /tenant/ }), 'common');
    await user.type(within(microsoft).getByLabelText(/Client secret/), 'secret');
    await user.type(within(microsoft).getByLabelText(/Current password/), ADMIN_PASSWORD);
    await user.click(within(microsoft).getByRole('button', { name: 'Save' }));
    expect(await within(microsoft).findByText(/Enter one tenant: a GUID or a domain/)).toBeInTheDocument();
  });

  it('only shows a client set by the server', async () => {
    renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({
        items: [{ ...GOOGLE_STORED, source: 'server', updated_at: null }, empty('microsoft_365')],
      }),
    });
    const google = await screen.findByTestId('connector-google_drive');
    expect(within(google).getByText('Set by the server')).toBeInTheDocument();
    expect(within(google).queryByRole('button', { name: 'Save' })).toBeNull();
    expect(within(google).getByText('123-abc.apps.googleusercontent.com')).toBeInTheDocument();
  });

  it('warns when PUBLIC_URL is missing', async () => {
    const noUrl = (type: 'google_drive' | 'microsoft_365') => ({
      ...empty(type),
      redirect_uri: null,
      public_url_configured: false,
    });
    renderAt('/admin/connectors', CONNECTORS_ADMIN, {
      'GET /connectors': jsonResponse({ items: [noUrl('google_drive'), noUrl('microsoft_365')] }),
    });
    expect(await screen.findByText(/PUBLIC_URL is not set/)).toBeInTheDocument();
    expect(screen.queryByTestId('redirect-uri')).toBeNull();
  });
});

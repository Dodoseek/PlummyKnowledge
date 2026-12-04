import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it } from 'vitest';

import { AppProviders } from '../../app/providers/AppProviders';
import { routes } from '../../app/routes';
import { makeStore } from '../../app/store/store';
import { browserStorageDump, INITIALIZED, jsonResponse, mockApi, problem, requestOf } from '../../test/utils';

const TOKEN = 'r3SeT-token_value-0123456789abcdefABCDEFxyz';
const PASSWORD = 'a long and private passphrase';
const SENT = /If an account with a password exists for this address/;

function renderAt(path: string) {
  const store = makeStore();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders store={store}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { router, store };
}

const accepted = () => new Response(null, { status: 202 });
const noContent = () => new Response(null, { status: 204 });

async function askFor(email: string) {
  await userEvent.type(await screen.findByLabelText(/^Email/), email);
  await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
}

async function choose(password: string, confirmation = password) {
  await userEvent.type(await screen.findByLabelText(/^New password/), password);
  await userEvent.type(screen.getByLabelText(/^Repeat password/), confirmation);
  await userEvent.click(screen.getByRole('button', { name: 'Set new password' }));
}

describe('ForgotPasswordPage', () => {
  it('sends the address and shows the same confirmation whatever the answer means', async () => {
    const fetchMock = mockApi({ 'POST /auth/password/reset-request': accepted() });
    renderAt('/forgot-password');
    await askFor('  ada@example.com ');
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'POST');
    expect(await request!.json()).toEqual({ email: 'ada@example.com' });
  });

  it('does not send an empty address', async () => {
    const fetchMock = mockApi({});
    renderAt('/forgot-password');
    await userEvent.click(await screen.findByRole('button', { name: 'Send reset link' }));
    expect(await screen.findByText('Enter your email.')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('explains the rate limit', async () => {
    mockApi({ 'POST /auth/password/reset-request': problem(429, 'rate_limited') });
    renderAt('/forgot-password');
    await askFor('ada@example.com');
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();
  });

  it('shows an invalid address on the field', async () => {
    mockApi({
      'POST /auth/password/reset-request': problem(422, 'validation_error', {
        errors: [{ field: 'body.email', code: 'invalid_email', message: 'Enter a valid email.' }],
      }),
    });
    renderAt('/forgot-password');
    await askFor('ada');
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument();
  });
});

describe('ResetPasswordPage', () => {
  it('takes the token from the fragment, removes it from the URL and returns to sign in', async () => {
    const fetchMock = mockApi({
      'POST /auth/password/reset': noContent(),
      'GET /setup/status': jsonResponse(INITIALIZED),
      'GET /auth/me': problem(401, 'unauthenticated'),
      'GET /auth/oidc/config': jsonResponse({
        enabled: false,
        display_name: null,
        password_login_enabled: true,
        password_reset_enabled: true,
      }),
      'GET /health/ready': jsonResponse({ status: 'ready' }),
    });
    const { router, store } = renderAt(`/reset-password#token=${TOKEN}`);

    await waitFor(() => {
      expect(router.state.location.hash).toBe('');
    });
    await choose(PASSWORD);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/login');
    });
    expect(await screen.findByText(/Your password was changed/)).toBeInTheDocument();
    const request = fetchMock.mock.calls.map(requestOf).find((item) => item.method === 'POST');
    expect(await request!.json()).toEqual({ token: TOKEN, password: PASSWORD });
    expect(browserStorageDump()).not.toContain(TOKEN);
    expect(JSON.stringify(store.getState())).not.toContain(TOKEN);
    expect(JSON.stringify(store.getState())).not.toContain(PASSWORD);
  });

  it('explains that the full link is needed when there is no token', async () => {
    const fetchMock = mockApi({});
    renderAt('/reset-password');
    expect(await screen.findByText(/needs the full link/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ask for a new link' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('does not send mismatching passwords', async () => {
    const fetchMock = mockApi({});
    renderAt(`/reset-password#token=${TOKEN}`);
    await choose(PASSWORD, `${PASSWORD}!`);
    expect(await screen.findByText('The passwords do not match.')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('offers a new link for an invalid, expired or used one', async () => {
    mockApi({ 'POST /auth/password/reset': problem(400, 'password_reset_token_invalid') });
    renderAt(`/reset-password#token=${TOKEN}`);
    await choose(PASSWORD);
    expect(await screen.findByRole('alert')).toHaveTextContent(/invalid, expired or already used/);
    expect(screen.getByRole('link', { name: 'Ask for a new link' })).toBeInTheDocument();
    expect(screen.queryByLabelText(/^New password/)).not.toBeInTheDocument();
  });

  it('keeps the form for a password policy error', async () => {
    mockApi({
      'POST /auth/password/reset': problem(422, 'validation_error', {
        errors: [{ field: 'body.password', code: 'password_too_short', message: 'Too short.' }],
      }),
    });
    renderAt(`/reset-password#token=${TOKEN}`);
    await choose('short');
    expect(await screen.findByText('Password must be at least 12 characters long.')).toBeInTheDocument();
    expect(screen.getByLabelText(/^New password/)).toBeInTheDocument();
  });
});

describe('LoginPage password reset link', () => {
  const signedOut = {
    'GET /setup/status': jsonResponse(INITIALIZED),
    'GET /auth/me': problem(401, 'unauthenticated'),
    'GET /health/ready': jsonResponse({ status: 'ready' }),
  };

  it('offers "Forgot password?" when mail is configured', async () => {
    mockApi({
      ...signedOut,
      'GET /auth/oidc/config': jsonResponse({
        enabled: false,
        display_name: null,
        password_login_enabled: true,
        password_reset_enabled: true,
      }),
    });
    renderAt('/login');
    expect(await screen.findByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
  });

  it('hides the link without mail', async () => {
    mockApi({
      ...signedOut,
      'GET /auth/oidc/config': jsonResponse({
        enabled: false,
        display_name: null,
        password_login_enabled: true,
        password_reset_enabled: false,
      }),
    });
    renderAt('/login');
    expect(await screen.findByLabelText(/Password/)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Forgot password?' })).not.toBeInTheDocument();
  });
});

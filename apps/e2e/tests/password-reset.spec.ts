import { expect, test } from '@playwright/test';

import { ADMIN_SESSION_FILE, Api, FAKE_SMTP_URL, loadState, type E2eState } from './support/api';

/**
 * Password reset by email (ADR-027) against the fake mail relay of compose.e2e.yaml: the worker delivers the
 * link over STARTTLS with authentication, the link sets a new password once and signs the user out
 * everywhere; an unknown address gets the same answer and no message. The token never stays in the address bar
 * or the browser storage.
 */

interface Delivered {
  to: string[];
  subject: string;
  text: string;
  tls: boolean;
  authenticated: boolean;
}

const OLD_PASSWORD = 'E2e-reset-old-pass-0001';
const NEW_PASSWORD = 'E2e-reset-new-pass-0002';
const LINK = /(http:\/\/localhost:5173\/reset-password#token=([A-Za-z0-9_-]{43}))/;

let state: E2eState;
let admin: Api;

test.beforeAll(async () => {
  state = loadState();
  admin = await Api.fromSessionFile(ADMIN_SESSION_FILE);
});

test.afterAll(async () => {
  await admin.dispose();
});

async function delivered(to: string): Promise<Delivered[]> {
  const response = await fetch(`${FAKE_SMTP_URL}/_control/messages`);
  const { messages } = (await response.json()) as { messages: Delivered[] };
  return messages.filter((message) => message.to.includes(to));
}

/** A member with a password: created by the administrator, activated through the API. */
async function memberWithPassword(name: string): Promise<string> {
  const email = `${name}-${state.runId}@example.com`;
  const created = await admin.send<{ activation: { url: string } }>('POST', '/users', {
    email,
    display_name: name,
    roles: ['member'],
  });
  const token = new URL(created.activation.url).hash.replace(/^#token=/, '');
  const anonymous = await Api.anonymous();
  const activated = await anonymous.post('/api/v1/auth/activate', {
    data: { token, password: OLD_PASSWORD },
  });
  expect(activated.ok()).toBe(true);
  await anonymous.dispose();
  return email;
}

test('a forgotten password is reset through the emailed link', async ({ page, browser }) => {
  const email = await memberWithPassword('reset-user');

  // A session on another device: the reset ends it.
  const other = await browser.newContext();
  const otherPage = await other.newPage();
  await otherPage.goto('/login');
  await otherPage.getByLabel('Email').fill(email);
  await otherPage.getByLabel('Password').fill(OLD_PASSWORD);
  await otherPage.getByRole('button', { name: 'Sign in' }).click();
  await expect(otherPage.getByTestId('current-user')).toBeVisible();

  await page.goto('/login');
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible();
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByText(/If an account with a password exists for this address/)).toBeVisible();

  // The worker delivers the message through the relay: TLS and authentication, one link.
  await expect.poll(async () => (await delivered(email)).length, { timeout: 30_000 }).toBe(1);
  const message = (await delivered(email))[0]!;
  expect(message.tls).toBe(true);
  expect(message.authenticated).toBe(true);
  expect(message.subject).toBe('Reset your PlummyKnowledge password');
  const match = LINK.exec(message.text);
  expect(match).not.toBeNull();
  const link = match![1]!;
  const token = match![2]!;

  await page.goto(link);
  await expect(page.getByRole('heading', { name: 'Choose a new password' })).toBeVisible();
  // The token leaves the address bar at once and is stored nowhere in the browser.
  await expect(page).toHaveURL(/\/reset-password$/);
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(storage).not.toContain(token);
  expect(JSON.stringify(await page.context().cookies())).not.toContain(token);

  await page.getByLabel('New password').fill(NEW_PASSWORD);
  await page.getByLabel('Repeat password').fill(NEW_PASSWORD);
  await page.getByRole('button', { name: 'Set new password' }).click();
  await expect(page).toHaveURL(/\/login\?reset=done$/);
  await expect(page.getByText('Your password was changed. Sign in with the new password.')).toBeVisible();

  // Signed out everywhere.
  await otherPage.goto('/account');
  await expect(otherPage).toHaveURL(/\/login/);
  await other.close();

  // The old password no longer works, the new one does.
  const anonymous = await Api.anonymous();
  const refused = await anonymous.post('/api/v1/auth/login', { data: { email, password: OLD_PASSWORD } });
  expect(refused.status()).toBe(401);
  await anonymous.dispose();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(NEW_PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByTestId('current-user')).toBeVisible();

  // The link worked once.
  await page.context().clearCookies();
  await page.goto(link);
  await page.getByLabel('New password').fill('E2e-reset-third-pass-03');
  await page.getByLabel('Repeat password').fill('E2e-reset-third-pass-03');
  await page.getByRole('button', { name: 'Set new password' }).click();
  await expect(page.getByRole('alert')).toContainText('invalid, expired or already used');
  await expect(page.getByRole('link', { name: 'Ask for a new link' })).toBeVisible();
});

test('an unknown address gets the same answer and no message', async ({ page }) => {
  const stranger = `nobody-${state.runId}@example.com`;
  await page.goto('/forgot-password');
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible();
  await page.getByLabel('Email').fill(stranger);
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByText(/If an account with a password exists for this address/)).toBeVisible();

  // A message for a known address queued after it arrives; nothing ever arrives for the stranger.
  const known = await memberWithPassword('reset-control');
  const anonymous = await Api.anonymous();
  const accepted = await anonymous.post('/api/v1/auth/password/reset-request', { data: { email: known } });
  expect(accepted.status()).toBe(202);
  await anonymous.dispose();
  await expect.poll(async () => (await delivered(known)).length, { timeout: 30_000 }).toBe(1);
  expect(await delivered(stranger)).toHaveLength(0);
});

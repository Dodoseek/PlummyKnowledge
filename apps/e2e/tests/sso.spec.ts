import { expect, test, type Page } from '@playwright/test';

import { ADMIN_SESSION_FILE, Api, FAKE_OIDC_URL, loadState, type E2eState } from './support/api';

/**
 * Sign-in through the organization's identity provider (ADR-026) against the fake OpenID Connect provider of
 * compose.e2e.yaml (`link_only`): an invited user signs in and lands on the saved page, the administrator sees and
 * unlinks the identity (the user's identity-provider session ends), and refused sign-ins are explained on the
 * login page. Codes and tokens of the provider never reach the browser.
 */

let state: E2eState;
let admin: Api;

test.beforeAll(async () => {
  state = loadState();
  admin = await Api.fromSessionFile(ADMIN_SESSION_FILE);
});

test.afterAll(async () => {
  await admin.dispose();
});

interface User {
  id: string;
  status: string;
  has_password: boolean;
}

async function invite(name: string): Promise<{ id: string; email: string }> {
  const email = `${name}-${state.runId}@example.com`;
  const created = await admin.send<{ user: User }>('POST', '/users', {
    email,
    display_name: name,
    roles: ['member'],
  });
  return { id: created.user.id, email };
}

/** On the login page: "Sign in with E2E SSO", then the fake provider's own page. */
async function signInWithSso(
  page: Page,
  email: string,
  { verified = true, deny = false }: { verified?: boolean; deny?: boolean } = {},
): Promise<void> {
  await page.getByRole('link', { name: 'Sign in with E2E SSO' }).click();
  await expect(page.getByRole('heading', { name: 'E2E identity provider' })).toBeVisible();
  if (deny) {
    await page.getByRole('button', { name: 'Deny' }).click();
    return;
  }
  await page.getByRole('textbox', { name: 'Email' }).fill(email);
  if (!verified) await page.getByRole('checkbox', { name: 'Email verified' }).uncheck();
  await page.getByRole('button', { name: 'Continue' }).click();
}

async function issuedByProvider(): Promise<string[]> {
  const response = await fetch(`${FAKE_OIDC_URL}/_control/tokens`);
  return ((await response.json()) as { tokens: string[] }).tokens;
}

test('an invited user signs in through the identity provider; unlinking ends that session', async ({
  page,
  browser,
}) => {
  const user = await invite('sso-user');

  // A protected page sends the visitor to the login page; the identity provider brings them back to it.
  await page.goto('/chat');
  await expect(page).toHaveURL(/\/login\?next=/);
  await signInWithSso(page, user.email);
  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByTestId('current-user')).toBeVisible();

  // No code or token of the provider is in the address bar, the page, the cookies or the browser storage.
  const issued = await issuedByProvider();
  expect(issued.length).toBeGreaterThan(0);
  const html = await page.content();
  const cookies = JSON.stringify(await page.context().cookies());
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  for (const value of issued) {
    expect(page.url()).not.toContain(value);
    expect(html).not.toContain(value);
    expect(cookies).not.toContain(value);
    expect(storage).not.toContain(value);
  }

  await page.goto('/account');
  await expect(page.getByTestId('session-row').first()).toContainText('Identity provider');

  // The invitation is used: the account is active and has no password.
  const signedIn = await admin.get<User>(`/users/${user.id}`);
  expect(signedIn.status).toBe('active');
  expect(signedIn.has_password).toBe(false);

  // The administrator sees the identity and unlinks it.
  const adminContext = await browser.newContext({ storageState: ADMIN_SESSION_FILE });
  const adminPage = await adminContext.newPage();
  await adminPage.goto(`/admin/users/${user.id}`);
  const row = adminPage.getByTestId('identity-row');
  await expect(row).toContainText(user.email);
  await expect(row).toContainText('http://fake-oidc:8080');
  await expect(adminPage.getByText('Password: not set (identity provider only)')).toBeVisible();
  await row.getByRole('button', { name: 'Unlink' }).click();
  await adminPage.getByRole('button', { name: 'Confirm unlink' }).click();
  await expect(adminPage.getByText('No linked identities.')).toBeVisible();
  await adminContext.close();

  // The user's identity-provider session has ended.
  await page.goto('/account');
  await expect(page).toHaveURL(/\/login/);

  // The next sign-in links the account again by its verified email.
  await signInWithSso(page, user.email);
  await expect(page.getByTestId('current-user')).toBeVisible();
  const identities = await admin.get<{ items: unknown[] }>(`/users/${user.id}/identities`);
  expect(identities.items).toHaveLength(1);
});

test('refused sign-ins are explained on the login page', async ({ page }) => {
  await page.goto('/login');
  await signInWithSso(page, '', { deny: true });
  await expect(page).toHaveURL(/\/login\?error=oidc_denied$/);
  await expect(page.getByText('Sign-in was cancelled at the identity provider.')).toBeVisible();

  // link_only: a person nobody invited does not get an account.
  await signInWithSso(page, `stranger-${state.runId}@example.com`);
  await expect(page).toHaveURL(/\/login\?error=oidc_not_linked$/);
  await expect(page.getByText(/There is no account for you on this instance yet/)).toBeVisible();

  // An invited user whose email the provider has not verified is not linked.
  const unverified = await invite('sso-unverified');
  await signInWithSso(page, unverified.email, { verified: false });
  await expect(page).toHaveURL(/\/login\?error=oidc_email_unverified$/);
  await expect(page.getByText(/has not confirmed your email address/)).toBeVisible();
  const user = await admin.get<User>(`/users/${unverified.id}`);
  expect(user.status).toBe('invited');
});

import { expect, test } from '@playwright/test';

import {
  ADMIN,
  ADMIN_SESSION_FILE,
  FAKE_SMTP_RELAY,
  loadState,
  waitForMail,
  type E2eState,
} from './support/api';

/**
 * Administration → Mail and email invitations (ADR-028 §2, §5) against the fake relay the global setup entered
 * in the setup wizard: the settings come from the database, a change needs the administrator's password, the
 * test message and the invitation go through the relay with TLS and authentication, and the relay password is
 * never shown.
 */

const PASSWORD = 'E2e-invited-pass-0001';
let state: E2eState;

test.beforeAll(() => {
  state = loadState();
});

test.use({ storageState: ADMIN_SESSION_FILE });

test('the administrator sees the mail settings from the wizard and sends a test message', async ({ page }) => {
  await page.goto('/admin');
  await page.getByRole('link', { name: /Mail/ }).click();
  await expect(page).toHaveURL(/\/admin\/mail$/);
  await expect(page.getByLabel('SMTP server')).toHaveValue(FAKE_SMTP_RELAY.host);
  await expect(page.getByLabel('Account', { exact: true })).toHaveValue(FAKE_SMTP_RELAY.username);
  await expect(page.getByLabel('Password', { exact: true })).toHaveValue('');
  await expect(page.locator('body')).not.toContainText(FAKE_SMTP_RELAY.password);

  const to = `mail-check-${state.runId}@example.com`;
  await page.getByLabel('Send a test message to').fill(to);
  await page.getByRole('button', { name: 'Send test message' }).click();
  // The relay answers synchronously; the message is in the fake relay before the page shows the result.
  const message = await waitForMail(to, /test message/, 15_000);
  expect(message.tls).toBe(true);
  expect(message.authenticated).toBe(true);
  await expect(page.getByText(/Test message sent/)).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('changing the mail settings needs the administrator password', async ({ page }) => {
  await page.goto('/admin/mail');
  const sender = page.getByLabel('From address');
  await expect(sender).toHaveValue(FAKE_SMTP_RELAY.sender);

  await page.getByLabel('Current password').fill('not-the-admin-password');
  await page.getByRole('button', { name: 'Save mail settings' }).click();
  await expect(page.getByText('The current password is incorrect.')).toBeVisible();

  // The sender alone may change without the relay password; the administrator's password confirms it.
  await sender.fill(FAKE_SMTP_RELAY.sender);
  await page.getByLabel('Current password').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Save mail settings' }).click();
  await expect(page.getByText(/Mail settings saved/)).toBeVisible();
  await expect(page.getByLabel('Current password')).toHaveValue('');
});

test('an invited user activates the account from the emailed link', async ({ page, browser }) => {
  const email = `invited-${state.runId}@example.com`;
  await page.goto('/admin/users');
  await page.getByRole('button', { name: 'Invite user' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel(/^Email/).fill(email);
  await dialog.getByLabel(/^Name/).fill('Invited by email');
  // Chakra hides the native input: click the label, as a user does.
  await dialog.getByText('Send the activation link by email').click();
  await expect(dialog.getByRole('checkbox', { name: /activation link by email/ })).toBeChecked();
  await dialog.getByRole('button', { name: 'Create and send' }).click();
  await expect(dialog.getByText(`The invitation is on its way to ${email}.`)).toBeVisible();
  await expect(dialog.getByTestId('activation-link')).toHaveCount(0);

  const invitation = await waitForMail(email, /invited/);
  expect(invitation.tls && invitation.authenticated).toBe(true);
  const link = /(http:\/\/localhost:5173\/activate#token=[A-Za-z0-9_-]+)/.exec(invitation.text)?.[1];
  expect(link).toBeDefined();

  // A clean browser: contexts inherit `test.use` storage, and signing in there would end the admin session.
  const invited = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const invitedPage = await invited.newPage();
  await invitedPage.goto(link!);
  await invitedPage.getByLabel('New password').fill(PASSWORD);
  await invitedPage.getByLabel('Repeat password').fill(PASSWORD);
  await invitedPage.getByRole('button', { name: 'Activate and sign in' }).click();
  await expect(invitedPage.getByTestId('current-user')).toBeVisible();
  expect(invitedPage.url()).not.toContain('token=');
  await invited.close();
});

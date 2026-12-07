import { expect, test, type Page } from '@playwright/test';

import { ADMIN_SESSION_FILE, Api, loadState, type E2eState } from './support/api';
import { choose } from './support/fixtures';

/**
 * Interface language (ADR-029): before sign-in it follows the browser and the choice made in this browser;
 * a signed-in user's choice is kept on the server and follows them to another device.
 */

const PASSWORD = 'E2e-language-pass-0001';

let state: E2eState;
let admin: Api;

test.beforeAll(async () => {
  state = loadState();
  admin = await Api.fromSessionFile(ADMIN_SESSION_FILE);
});

test.afterAll(async () => {
  await admin.dispose();
});

async function activeMember(name: string): Promise<string> {
  const email = `${name}-${state.runId}@example.com`;
  const created = await admin.send<{ activation: { url: string } }>('POST', '/users', {
    email,
    display_name: name,
    roles: ['member'],
  });
  const token = new URL(created.activation.url).hash.replace(/^#token=/, '');
  const anonymous = await Api.anonymous();
  const activated = await anonymous.post('/api/v1/auth/activate', { data: { token, password: PASSWORD } });
  expect(activated.ok()).toBe(true);
  await anonymous.dispose();
  return email;
}

/** The language list is named in the current language, so its name changes when the choice is made. */
const LANGUAGE = { name: /^(Language|Язык)$/ };

async function signIn(
  page: Page,
  email: string,
  labels: { email: string; password: string; submit: string },
) {
  await page.goto('/login');
  await page.getByLabel(labels.email).fill(email);
  await page.getByLabel(labels.password).fill(PASSWORD);
  await page.getByRole('button', { name: labels.submit }).click();
  await expect(page.getByTestId('current-user')).toBeVisible();
}

test('the sign-in page follows the browser language and remembers a switch', async ({ browser }) => {
  const context = await browser.newContext({ locale: 'ru-RU' });
  const page = await context.newPage();

  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Вход' })).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'ru');

  await choose(page, page.getByRole('combobox', LANGUAGE), 'en');
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();

  await page.reload();
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  expect(await page.evaluate(() => window.localStorage.getItem('plummy.locale'))).toBe('en');
  await context.close();
});

test("a signed-in user's language is saved and follows them to another device", async ({ browser }) => {
  const email = await activeMember('language-user');
  const english = { email: 'Email', password: 'Password', submit: 'Sign in' };

  const first = await browser.newContext({ locale: 'en-US' });
  const page = await first.newPage();
  await signIn(page, email, english);
  await page.goto('/account');
  await expect(page.getByRole('heading', { name: 'My account' })).toBeVisible();
  await choose(page, page.getByRole('combobox', LANGUAGE), 'ru');
  await expect(page.getByRole('heading', { name: 'Мой аккаунт' })).toBeVisible();
  await first.close();

  // Another device with an English browser and nothing remembered: the server's choice wins after sign-in.
  const second = await browser.newContext({ locale: 'en-US' });
  const other = await second.newPage();
  await signIn(other, email, english);
  await other.goto('/account');
  await expect(other.getByRole('heading', { name: 'Мой аккаунт' })).toBeVisible();
  await expect(other.locator('html')).toHaveAttribute('lang', 'ru');
  await second.close();
});

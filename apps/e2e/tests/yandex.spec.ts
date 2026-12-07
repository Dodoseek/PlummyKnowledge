import { expect, test, type Page } from '@playwright/test';

import { ADMIN, ADMIN_SESSION_FILE, FAKE_YANDEX_URL, loadState, type E2eState } from './support/api';
import { choose, openSignedIn } from './support/fixtures';

/**
 * The Yandex Disk connector end to end (ADR-040) against the fake Yandex ID and Disk of compose.e2e.yaml: the
 * administrator enters the OAuth client on the settings page (ADR-034, no environment variables) → OAuth in the
 * browser → folder → initial sync → search → a file deleted on the Disk leaves the index after the next sync →
 * disconnect revokes the grant at Yandex. Tokens never reach the browser; a file outside the folder is never
 * indexed.
 */

// The test client of the fake (compose.e2e.yaml), not a real Yandex app.
const CLIENT_ID = 'e2e00000000000000000000000000e2e';
const CLIENT_SECRET = 'e2e-fake-yandex-client-value';

let state: E2eState;

test.beforeAll(() => {
  state = loadState();
});

async function search(page: Page, query: string): Promise<void> {
  await page.getByRole('tab', { name: 'Search' }).click();
  await page.getByRole('textbox', { name: 'Query' }).fill(query);
  await choose(page, page.getByRole('combobox', { name: 'Mode' }), 'keyword');
  await page.getByRole('button', { name: 'Search' }).click();
}

async function control<T>(path: string): Promise<T> {
  return (await (await fetch(`${FAKE_YANDEX_URL}/_control/${path}`)).json()) as T;
}

test.describe('administrator', () => {
  test.use({ storageState: ADMIN_SESSION_FILE });

  test('sets up Yandex Disk, syncs a folder, drops a deleted file and revokes the grant', async ({
    page,
  }) => {
    test.setTimeout(240_000);
    await openSignedIn(page, '/admin/connectors');
    const card = page.getByTestId('connector-yandex_disk');
    await expect(card.getByTestId('redirect-uri')).toContainText('/api/v1/data-sources/oauth/callback');
    await card.getByRole('textbox', { name: /Client ID/ }).fill(CLIENT_ID);
    await card.getByLabel(/Client secret/).fill(CLIENT_SECRET);
    await card.getByLabel(/Current password/).fill(ADMIN.password);
    await card.getByRole('button', { name: 'Save' }).click();
    await expect(card.getByText('Configured', { exact: true })).toBeVisible();

    const kb = state.yandexKnowledgeBase;
    await openSignedIn(page, `/knowledge-bases/${kb.id}?tab=sources`);
    await expect(page.getByRole('heading', { name: kb.name })).toBeVisible();
    await choose(page, page.getByRole('combobox', { name: 'Provider' }), 'yandex_disk');
    await page.getByRole('textbox', { name: 'Source name' }).fill('Team Disk');
    await page.getByRole('button', { name: 'Add source' }).click();
    await page.getByRole('button', { name: 'Connect Yandex account' }).click();

    // The fake consent page approves at once and sends the browser back to the callback.
    await expect(page).toHaveURL(new RegExp(`/knowledge-bases/${kb.id}\\?tab=sources$`));
    await expect(page.getByTestId('oauth-notice')).toContainText('“Team Disk” is connected.');
    await expect(page.getByTestId('granted-scopes')).toContainText('cloud_api:disk.read');
    await expect(page.getByText(/the whole Yandex Disk of this account/)).toBeVisible();
    await expect(page.getByText('E2E Disk Bot <e2e-disk>')).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Sync schedule' })).toContainText('Every hour');

    await page.getByRole('button', { name: 'Choose folder' }).click();
    const picker = page.getByTestId('folder-picker');
    await picker.getByRole('button', { name: 'Library: Yandex Disk' }).click();
    await picker.getByRole('button', { name: 'Choose Contracts' }).click();
    await expect(page.getByRole('definition').filter({ hasText: 'Contracts' })).toBeVisible();

    await expect(page.getByTestId('latest-sync-job')).toContainText('succeeded', { timeout: 90_000 });
    await expect(page.getByTestId('latest-sync-job')).toContainText('2 added');
    await page.getByRole('tab', { name: 'Documents' }).click();
    const documents = page.getByRole('table');
    await expect(documents.getByRole('row', { name: /nda\.md.*indexed/ })).toBeVisible({ timeout: 120_000 });
    await expect(documents.getByRole('row', { name: /terms\.txt.*indexed/ })).toBeVisible({
      timeout: 120_000,
    });
    await expect(page.getByText('outside.txt')).toHaveCount(0);

    await search(page, 'Kestrava-4417 confidentiality code');
    await expect(page.getByTestId('search-hit').first()).toContainText('nda.md');
    await search(page, 'Brannoch-6620');
    await expect(page.getByText('Nothing found.')).toBeVisible();

    const { tokens } = await control<{ tokens: string[] }>('tokens');
    expect(tokens.length).toBeGreaterThan(0);
    const listed = await (await page.request.get(`/api/v1/data-sources?knowledge_base_id=${kb.id}`)).text();
    const html = await page.content();
    for (const token of tokens) {
      expect(listed).not.toContain(token);
      expect(html).not.toContain(token);
    }

    // The file is deleted on the Disk: its revision changes and the next sync walks the folder again.
    const removed = await fetch(`${FAKE_YANDEX_URL}/_control/remove`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: 'nda.md' }),
    });
    expect(removed.ok).toBe(true);
    await page.getByRole('tab', { name: 'External sources' }).click();
    await page.getByRole('button', { name: 'Sync now' }).click();
    await expect(page.getByTestId('latest-sync-job')).toContainText('1 deleted', { timeout: 90_000 });
    await page.getByRole('tab', { name: 'Documents' }).click();
    await expect(documents.getByText('nda.md')).toHaveCount(0, { timeout: 30_000 });
    await search(page, 'Kestrava-4417 confidentiality code');
    await expect(page.getByText('Nothing found.')).toBeVisible();

    // Disconnecting revokes the device's tokens at Yandex: nothing of this connection stays usable there.
    await page.getByRole('tab', { name: 'External sources' }).click();
    type Revoked = { devices: string[]; live_tokens: number };
    const before = await control<Revoked>('revoked');
    await page.getByRole('button', { name: 'Disconnect', exact: true }).click();
    await page.getByRole('button', { name: 'Disconnect account' }).click();
    await expect(page.getByText('Not connected to a Yandex account.')).toBeVisible();
    await expect(page.getByTestId('revoke-hint')).toHaveCount(0);
    // One more device revoked, and its tokens are gone (other runs on the same stack may leave their own).
    await expect
      .poll(async () => (await control<Revoked>('revoked')).devices.length)
      .toBe(before.devices.length + 1);
    expect((await control<Revoked>('revoked')).live_tokens).toBeLessThan(before.live_tokens);
  });
});

import { expect, test, type Page } from '@playwright/test';

import { ADMIN_SESSION_FILE, Api, FAKE_HUB_URL, loadState, MEMBER_SESSION_FILE } from './support/api';
import { choose, openSignedIn } from './support/fixtures';

/**
 * The local embedding model end to end (ADR-043, ADR-042) with a tiny ONNX model from the fake Hugging Face of
 * compose.e2e.yaml: nothing is downloaded until the administrator asks → download and checks → on the disk, not
 * in memory → a knowledge base moves to it and back, search works all the way → unload keeps the files → delete
 * removes them and leaves the documents alone.
 */

const POLICY = `# Office parking

Office parking places are booked at reception every morning.

Парковка: место бронируют утром на reception.
`;

async function requestedFiles(): Promise<string[]> {
  return ((await (await fetch(`${FAKE_HUB_URL}/_requests`)).json()) as { files: string[] }).files;
}

async function searchByMeaning(page: Page, kb: string, query: string): Promise<void> {
  await openSignedIn(page, `/knowledge-bases/${kb}?tab=search`);
  await page.getByRole('textbox', { name: 'Query' }).fill(query);
  await choose(page, page.getByRole('combobox', { name: 'Mode' }), 'vector');
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByTestId('search-hit').first()).toContainText('parking.md');
}

async function moveTo(page: Page, kb: string, profileId: string): Promise<void> {
  await openSignedIn(page, `/knowledge-bases/${kb}?tab=settings`);
  await choose(page, page.getByRole('combobox', { name: 'Move to another model' }), profileId);
  await expect(page.getByTestId('reindex-warning')).toBeVisible();
  await page.getByRole('button', { name: 'Start', exact: true }).click();
  await expect(page.getByText('The knowledge base has moved to the new model.')).toBeVisible({
    timeout: 120_000,
  });
}

test.describe('administrator', () => {
  test.use({ storageState: ADMIN_SESSION_FILE });

  test('installs the local model, moves a knowledge base to it and back, unloads and deletes it', async ({
    page,
  }) => {
    test.setTimeout(300_000);
    const state = loadState();
    const api = await Api.fromSessionFile(ADMIN_SESSION_FILE);
    const kb = await api.send<{ id: string }>('POST', '/knowledge-bases', {
      name: `Parking ${state.runId}`,
      embedding_profile_id: state.embeddingProfile.id,
    });
    const { document } = await api.upload(kb.id, 'parking.md', POLICY);
    await api.waitIndexed(document.id);

    // The stack has been running for a while with the service on: nothing was downloaded.
    const before = await requestedFiles();
    await openSignedIn(page, '/admin/embedding-providers');
    const card = page.getByTestId('local-model');
    await expect(card.getByText('Not installed')).toBeVisible();
    await expect(card.getByTestId('local-model-active')).toHaveText('Not active');
    await expect(card.getByTestId('local-model-service-off')).toHaveCount(0);
    expect(await requestedFiles()).toEqual(before);

    await card.getByRole('button', { name: 'Download and install' }).click();
    await expect(card.getByRole('progressbar', { name: 'Downloading' })).toBeVisible();
    await expect(card.getByText('Installed', { exact: true })).toBeVisible({ timeout: 90_000 });
    // Installed is neither loaded nor active.
    await expect(card.getByText('Not loaded')).toBeVisible();
    await expect(card.getByTestId('local-model-active')).toHaveText('Not active');
    expect((await requestedFiles()).slice(before.length).sort()).toEqual([
      'model.onnx',
      'model.onnx_data',
      'tokenizer.json',
    ]);

    await card.getByRole('button', { name: 'Test', exact: true }).click();
    await expect(card.getByTestId('local-model-test')).toContainText('1024 dimensions');
    await expect(card.getByText('Ready', { exact: true })).toBeVisible();

    await card.getByRole('button', { name: 'Use for new ones' }).click();
    await expect(card.getByTestId('local-model-active')).toHaveText('Active');
    await expect(card.getByRole('button', { name: 'Delete from the disk' })).toBeDisabled();
    const providers = await api.get<{
      bge_m3: { embedding_profile_id: string };
    }>('/settings/embedding-providers');
    const local = providers.bge_m3.embedding_profile_id;

    // Unloaded and still active: the next request loads the model by itself.
    await card.getByRole('button', { name: 'Unload from memory' }).click();
    await expect(card.getByText('Not loaded')).toBeVisible();
    await expect(card.getByTestId('local-model-active')).toHaveText('Active');

    await searchByMeaning(page, kb.id, 'book a parking place'); // with the vectors of the external model
    await moveTo(page, kb.id, local);
    await searchByMeaning(page, kb.id, 'book a parking place');
    await searchByMeaning(page, kb.id, 'как бронируют место');
    await openSignedIn(page, '/admin/embedding-providers');
    await expect(card.getByText('Ready', { exact: true })).toBeVisible();

    // Back to the external model, whose vectors were kept; then nothing uses the local one.
    await moveTo(page, kb.id, state.embeddingProfile.id);
    await openSignedIn(page, '/admin/embedding-providers');
    await card.getByRole('button', { name: 'Do not use for new ones' }).click();
    await expect(card.getByTestId('local-model-active')).toHaveText('Not active');

    await card.getByRole('button', { name: 'Delete from the disk' }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
    await expect(card.getByText('Not installed')).toBeVisible({ timeout: 30_000 });
    await expect(card.getByRole('button', { name: 'Download and install' })).toBeEnabled();
    await searchByMeaning(page, kb.id, 'book a parking place');
    await api.dispose();
  });
});

test.describe('member', () => {
  test.use({ storageState: MEMBER_SESSION_FILE });

  test('cannot see or manage the local model', async ({ page }) => {
    await openSignedIn(page, '/admin/embedding-providers');
    await expect(page.getByTestId('local-model')).toHaveCount(0);
    const status = await page.request.get('/api/v1/settings/embedding-providers/bge-m3/status');
    expect(status.status()).toBe(403);
  });
});

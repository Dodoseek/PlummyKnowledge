import { mkdirSync, readFileSync } from 'node:fs';
import { dirname } from 'node:path';

import { chromium } from '@playwright/test';

import {
  ADMIN,
  ADMIN_SESSION_FILE,
  Api,
  BASE_URL,
  FAKE_SMTP_RELAY,
  FAKE_GOOGLE_URL,
  FAKE_MICROSOFT_URL,
  FAKE_YANDEX_URL,
  FAKE_LLM_URL,
  MEMBER_PASSWORD,
  MEMBER_SESSION_FILE,
  saveState,
  waitForMail,
} from './api';
import { choose } from './fixtures';

/**
 * Sets up a fresh instance in the browser with the setup wizard (ADR-028), then prepares it through the public
 * API, as an administrator would in the UI: provider (the fake OpenAI-compatible server) → models → embedding profile → two knowledge bases with one
 * Markdown document each → indexing → two assistants → a member with access to HR only; an empty knowledge base
 * for the Google Drive test.
 * Names carry a run ID, so the setup can run again on the same stack.
 */

const HANDBOOK = `# Employee handbook

## Vacation

Vacation requests are filed two weeks ahead in the HR portal. Your manager approves them within three days.

## Remote work

Remote work is allowed up to three days a week after the probation period.
`;

const FINANCE_SECRET = 'Zephyrine-7781';
const SALARIES = `# Salary review

The salary review happens in March. The internal budget code is ${FINANCE_SECRET} and must stay confidential.
`;

interface Page<T> {
  items: T[];
}
interface Id {
  id: string;
}

/**
 * The setup wizard on a fresh stack, from the link of `setup link`: language → organization → the fake relay
 * (custom SMTP server) with a mandatory test message → administrator → the code worker-mail delivers through the
 * relay.
 * The mail settings it saves are the ones every later test uses: the stack has no SMTP_HOST.
 */
async function runSetupWizard(token: string): Promise<void> {
  const browser = await chromium.launch();
  const page = await browser.newPage({ baseURL: BASE_URL });
  try {
    await page.goto(`/setup#token=${encodeURIComponent(token)}`);
    // The first step is the language (ADR-029 §6): the browser's English is already picked.
    await page.getByRole('radio', { name: 'English' }).check();
    await page.getByRole('button', { name: 'Next' }).click();
    await page.getByLabel('Organization name').fill('E2E Organization');
    await page.getByRole('button', { name: 'Next' }).click();

    await choose(page, page.getByLabel('Mail provider'), 'custom');
    await page.getByLabel('SMTP server').fill(FAKE_SMTP_RELAY.host);
    await page.getByLabel('Port', { exact: true }).fill(FAKE_SMTP_RELAY.port);
    await page.getByLabel('From address').fill(FAKE_SMTP_RELAY.sender);
    await page.getByLabel('Account', { exact: true }).fill(FAKE_SMTP_RELAY.username);
    await page.getByLabel('Password', { exact: true }).fill(FAKE_SMTP_RELAY.password);
    await page.getByRole('button', { name: 'Save mail settings' }).click();
    await page.getByLabel('Send a test message to').fill(ADMIN.email);
    await page.getByRole('button', { name: 'Send test message' }).click();
    await page.getByText(/Test message sent/).waitFor();
    await waitForMail(ADMIN.email, /test message/);
    await page.getByRole('button', { name: 'Next' }).click();

    await page.getByLabel('Administrator email').fill(ADMIN.email);
    await page.getByLabel(/^Name/).fill(ADMIN.displayName);
    await page.getByLabel(/^Password/).fill(ADMIN.password);
    await page.getByLabel('Repeat password').fill(ADMIN.password);
    await page.getByRole('button', { name: 'Send confirmation code' }).click();
    const message = await waitForMail(ADMIN.email, /confirmation code/);
    if (!message.tls || !message.authenticated) throw new Error('the code was not sent over TLS with AUTH');
    const code = /\b(\d{6})\b/.exec(message.text)?.[1];
    if (code === undefined) throw new Error('no code in the confirmation message');
    await page.getByLabel('Confirmation code').fill(code);
    await page.getByRole('button', { name: 'Confirm and finish' }).click();
    // The wizard signs the administrator in and leaves the token nowhere in the address bar.
    await page.getByTestId('current-user').waitFor();
    if (page.url().includes(token)) throw new Error('the setup token stayed in the address bar');
  } catch (error) {
    mkdirSync('test-results', { recursive: true });
    await page.screenshot({ path: 'test-results/setup-wizard-failure.png', fullPage: true });
    throw error;
  } finally {
    await browser.close();
  }
}

async function adminSession(): Promise<Api> {
  const context = await Api.anonymous();
  const status = (await (await context.get('/api/v1/setup/status')).json()) as { status: string };
  await context.dispose();
  if (status.status === 'uninitialized') {
    const file = process.env.E2E_SETUP_TOKEN_FILE ?? '/bootstrap/setup-token';
    await runSetupWizard(readFileSync(file, 'utf8').trim());
  }
  return Api.login(ADMIN.email, ADMIN.password);
}

async function waitIndexed(api: Api, documentId: string): Promise<void> {
  const deadline = Date.now() + 180_000;
  for (;;) {
    const document = await api.get<{ processing_status: string }>(`/documents/${documentId}`);
    if (document.processing_status === 'indexed') return;
    if (document.processing_status === 'failed') throw new Error(`document ${documentId} failed to index`);
    if (Date.now() > deadline)
      throw new Error(`document ${documentId} is still ${document.processing_status}`);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

export default async function globalSetup(): Promise<void> {
  const fakeLlm = await fetch(`${FAKE_LLM_URL}/health`);
  if (!fakeLlm.ok) throw new Error('The fake LLM is not reachable from the test runner.');
  const fakeGoogle = await fetch(`${FAKE_GOOGLE_URL}/health`);
  if (!fakeGoogle.ok) throw new Error('The fake Google is not reachable from the test runner.');
  const fakeMicrosoft = await fetch(`${FAKE_MICROSOFT_URL}/health`);
  if (!fakeMicrosoft.ok) throw new Error('The fake Microsoft is not reachable from the test runner.');
  const fakeYandex = await fetch(`${FAKE_YANDEX_URL}/health`);
  if (!fakeYandex.ok) throw new Error('The fake Yandex is not reachable from the test runner.');

  const runId = Date.now().toString(36);
  const api = await adminSession();
  try {
    const provider = await api.send<Id>('POST', '/providers', {
      name: `Fake LLM ${runId}`,
      provider_type: 'openai_compatible',
      base_url: `${FAKE_LLM_URL}/v1`,
      settings: { timeout_seconds: 30 },
      enabled: true,
    });
    const test = await api.send<{ status: string }>('POST', `/providers/${provider.id}/test`);
    if (test.status !== 'ok') throw new Error(`connection test failed: ${JSON.stringify(test)}`);
    const chatModel = await api.send<Id>('POST', `/providers/${provider.id}/models`, {
      model_id: 'fake-chat',
      context_window: 32000,
      max_output_tokens: 1024,
    });
    const profile = await api.send<Id>('POST', '/embedding-profiles', {
      name: `Fake embeddings ${runId}`,
      provider_id: provider.id,
      model_id: 'fake-embed',
      dimensions: 64,
      distance_metric: 'cosine',
      normalize: true,
    });

    const hrName = `HR ${runId}`;
    const financeName = `Finance ${runId}`;
    const hr = await api.send<Id>('POST', '/knowledge-bases', {
      name: hrName,
      embedding_profile_id: profile.id,
    });
    const finance = await api.send<Id>('POST', '/knowledge-bases', {
      name: financeName,
      embedding_profile_id: profile.id,
    });
    const driveName = `Drive ${runId}`;
    const drive = await api.send<Id>('POST', '/knowledge-bases', {
      name: driveName,
      embedding_profile_id: profile.id,
    });
    const microsoftName = `SharePoint ${runId}`;
    const microsoft = await api.send<Id>('POST', '/knowledge-bases', {
      name: microsoftName,
      embedding_profile_id: profile.id,
    });
    const yandexName = `Yandex Disk ${runId}`;
    const yandex = await api.send<Id>('POST', '/knowledge-bases', {
      name: yandexName,
      embedding_profile_id: profile.id,
    });
    const handbook = await api.upload(hr.id, 'handbook.md', HANDBOOK);
    const salaries = await api.upload(finance.id, 'salaries.md', SALARIES);
    await waitIndexed(api, handbook.document.id);
    await waitIndexed(api, salaries.document.id);

    const assistant = (name: string, knowledgeBaseId: string) =>
      api.send<Id>('POST', '/assistants', {
        name,
        instructions: 'Answer from the documents only.',
        model_config_id: chatModel.id,
        embedding_profile_id: profile.id,
        knowledge_base_ids: [knowledgeBaseId],
      });
    const hrAssistantName = `HR helper ${runId}`;
    const financeAssistantName = `Finance helper ${runId}`;
    const hrAssistant = await assistant(hrAssistantName, hr.id);
    const financeAssistant = await assistant(financeAssistantName, finance.id);

    const email = `member-${runId}@example.com`;
    const created = await api.send<{ user: Id; activation: { url: string } }>('POST', '/users', {
      email,
      display_name: `Member ${runId}`,
      roles: ['member'],
    });
    const token = new URL(created.activation.url).hash.replace(/^#token=/, '');
    // Activation signs the member in: that session is the one the tests use.
    const anonymous = await Api.anonymous();
    await Api.from(
      anonymous,
      await anonymous.post('/api/v1/auth/activate', { data: { token, password: MEMBER_PASSWORD } }),
    );
    mkdirSync(dirname(MEMBER_SESSION_FILE), { recursive: true });
    await anonymous.storageState({ path: MEMBER_SESSION_FILE });
    await anonymous.dispose();
    await api.context.storageState({ path: ADMIN_SESSION_FILE });
    await api.send('PUT', `/knowledge-bases/${hr.id}/access`, {
      grants: [{ principal_type: 'user', principal_id: created.user.id, access_level: 'read' }],
    });

    const found = await api.send<
      Page<{ chunk_id: string; document_id: string; document_version_id: string }>
    >('POST', `/knowledge-bases/${finance.id}/search`, { query: 'salary review budget', mode: 'keyword' });
    const [chunk] = found.items;
    if (chunk === undefined) throw new Error('the Finance document was not found by keyword search');

    saveState({
      runId,
      member: { email, password: MEMBER_PASSWORD, id: created.user.id },
      hrAssistant: { id: hrAssistant.id, name: hrAssistantName },
      financeAssistant: { id: financeAssistant.id, name: financeAssistantName },
      hrKnowledgeBase: { id: hr.id, name: hrName },
      financeKnowledgeBase: { id: finance.id, name: financeName },
      driveKnowledgeBase: { id: drive.id, name: driveName },
      microsoftKnowledgeBase: { id: microsoft.id, name: microsoftName },
      yandexKnowledgeBase: { id: yandex.id, name: yandexName },
      financeChunk: {
        documentId: chunk.document_id,
        versionId: chunk.document_version_id,
        chunkId: chunk.chunk_id,
      },
      financeSecret: FINANCE_SECRET,
    });
  } finally {
    await api.dispose();
  }
}

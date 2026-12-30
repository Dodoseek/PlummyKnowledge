import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { request, type APIRequestContext, type APIResponse } from '@playwright/test';

export const BASE_URL = process.env.E2E_BASE_URL ?? 'http://localhost:5173';
export const FAKE_LLM_URL = process.env.E2E_FAKE_LLM_URL ?? 'http://fake-llm:8080';
export const FAKE_GOOGLE_URL = process.env.E2E_FAKE_GOOGLE_URL ?? 'http://fake-google:8080';
export const FAKE_MICROSOFT_URL = process.env.E2E_FAKE_MICROSOFT_URL ?? 'http://fake-microsoft:8080';
export const FAKE_YANDEX_URL = process.env.E2E_FAKE_YANDEX_URL ?? 'http://fake-yandex:8080';
export const FAKE_OIDC_URL = process.env.E2E_FAKE_OIDC_URL ?? 'http://fake-oidc:8080';
export const FAKE_SMTP_URL = process.env.E2E_FAKE_SMTP_URL ?? 'http://fake-smtp:8080';
export const FAKE_HUB_URL = process.env.E2E_FAKE_HUB_URL ?? 'http://fake-hub:8080';

/**
 * Test accounts of the e2e instance only. The administrator is created by the first run on a fresh stack
 * (`docker compose -p plummy-e2e`); members get a new address on every run.
 */
export const ADMIN = {
  email: 'e2e-admin@example.com',
  password: 'E2e-admin-pass-0001',
  displayName: 'E2E Admin',
};
export const MEMBER_PASSWORD = 'E2e-member-pass-0001';

/** The fake relay of compose.e2e.yaml, entered in the setup wizard (test values of the e2e stack only). */
export const FAKE_SMTP_RELAY = {
  host: 'fake-smtp',
  port: '2525',
  sender: 'PlummyKnowledge <kb@example.com>',
  username: 'e2e-relay',
  password: 'e2e-fake-smtp-relay-value',
};

/** A message the fake relay accepted (`GET /_control/messages`). */
export interface DeliveredMail {
  to: string[];
  subject: string;
  text: string;
  tls: boolean;
  authenticated: boolean;
}

export async function deliveredMail(to: string): Promise<DeliveredMail[]> {
  const response = await fetch(`${FAKE_SMTP_URL}/_control/messages`);
  const { messages } = (await response.json()) as { messages: DeliveredMail[] };
  return messages.filter((message) => message.to.includes(to));
}

/** Waits for a message to `to` whose subject matches, delivered by worker-mail. */
export async function waitForMail(to: string, subject: RegExp, timeoutMs = 30_000): Promise<DeliveredMail> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const found = (await deliveredMail(to)).filter((message) => subject.test(message.subject)).at(-1);
    if (found !== undefined) return found;
    if (Date.now() > deadline) throw new Error(`no message "${String(subject)}" to ${to}`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

/** What the global setup created, shared with the tests through a file. */
export interface E2eState {
  runId: string;
  member: { email: string; password: string; id: string };
  hrAssistant: { id: string; name: string };
  financeAssistant: { id: string; name: string };
  hrKnowledgeBase: { id: string; name: string };
  financeKnowledgeBase: { id: string; name: string };
  /** An empty knowledge base for the Google Drive source (connected in the browser by the test). */
  driveKnowledgeBase: { id: string; name: string };
  /** An empty knowledge base for the Microsoft 365 source. */
  microsoftKnowledgeBase: { id: string; name: string };
  /** An empty knowledge base for the Yandex Disk source. */
  yandexKnowledgeBase: { id: string; name: string };
  /** The external embedding profile every knowledge base starts with. */
  embeddingProfile: { id: string; name: string };
  financeChunk: { documentId: string; versionId: string; chunkId: string };
  /** Words that exist only in the Finance document: they must never reach the model for the member. */
  financeSecret: string;
}

const STATE_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '../../.state');
const STATE_FILE = resolve(STATE_DIR, 'e2e.json');

/**
 * Browser sessions (cookies) saved by the global setup. Signing in once per role keeps the tests under the login
 * rate limit; one test still signs in through the login page.
 */
export const MEMBER_SESSION_FILE = resolve(STATE_DIR, 'member-session.json');
export const ADMIN_SESSION_FILE = resolve(STATE_DIR, 'admin-session.json');

export function saveState(state: E2eState): void {
  mkdirSync(dirname(STATE_FILE), { recursive: true });
  writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
}

export function loadState(): E2eState {
  return JSON.parse(readFileSync(STATE_FILE, 'utf8')) as E2eState;
}

/** A signed-in API client: cookie in the context, CSRF token and trusted Origin on every request. */
export class Api {
  private constructor(
    readonly context: APIRequestContext,
    private csrf: string,
  ) {}

  static async anonymous(): Promise<APIRequestContext> {
    // The backend checks Origin on state-changing requests (ADR-013): the browser would send the UI's origin.
    return request.newContext({ baseURL: BASE_URL, extraHTTPHeaders: { Origin: BASE_URL } });
  }

  static async from(context: APIRequestContext, session: APIResponse): Promise<Api> {
    await expectOk(session);
    const body = (await session.json()) as { csrf_token: string };
    return new Api(context, body.csrf_token);
  }

  /** An API client on a session saved by the global setup (no new sign-in, so no login rate limit). */
  static async fromSessionFile(file: string): Promise<Api> {
    const context = await request.newContext({
      baseURL: BASE_URL,
      extraHTTPHeaders: { Origin: BASE_URL },
      storageState: file,
    });
    return Api.from(context, await context.get('/api/v1/auth/me'));
  }

  static async login(email: string, password: string): Promise<Api> {
    const context = await Api.anonymous();
    return Api.from(context, await context.post('/api/v1/auth/login', { data: { email, password } }));
  }

  private headers() {
    return { 'X-CSRF-Token': this.csrf };
  }

  async get<T>(path: string): Promise<T> {
    const response = await this.context.get(`/api/v1${path}`);
    await expectOk(response);
    return (await response.json()) as T;
  }

  async send<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, data?: unknown): Promise<T> {
    const response = await this.context.fetch(`/api/v1${path}`, { method, data, headers: this.headers() });
    await expectOk(response);
    return (response.status() === 204 ? undefined : await response.json()) as T;
  }

  async upload(
    knowledgeBaseId: string,
    filename: string,
    content: string,
  ): Promise<{ document: { id: string } }> {
    const response = await this.context.post('/api/v1/documents', {
      headers: this.headers(),
      // knowledge_base_id goes before the file: access is checked before the first byte is stored.
      multipart: {
        knowledge_base_id: knowledgeBaseId,
        file: { name: filename, mimeType: 'text/markdown', buffer: Buffer.from(content) },
      },
    });
    await expectOk(response);
    return (await response.json()) as { document: { id: string } };
  }

  async waitIndexed(documentId: string): Promise<void> {
    const deadline = Date.now() + 180_000;
    for (;;) {
      const document = await this.get<{ processing_status: string }>(`/documents/${documentId}`);
      if (document.processing_status === 'indexed') return;
      if (document.processing_status === 'failed') throw new Error(`document ${documentId} failed to index`);
      if (Date.now() > deadline)
        throw new Error(`document ${documentId} is still ${document.processing_status}`);
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }

  async dispose(): Promise<void> {
    await this.context.dispose();
  }
}

export async function expectOk(response: APIResponse): Promise<void> {
  if (!response.ok()) {
    // The problem body has a code and a safe message only (no secrets): useful in the test output.
    throw new Error(`${response.url()} → ${response.status()} ${await response.text()}`);
  }
}

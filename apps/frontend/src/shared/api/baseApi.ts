import {
  createApi,
  fetchBaseQuery,
  type BaseQueryFn,
  type FetchArgs,
  type FetchBaseQueryError,
} from '@reduxjs/toolkit/query/react';

import { selectCsrfToken } from '../auth/csrfSlice';
import { config } from '../config/env';

export const REQUEST_TIMEOUT_MS = 15_000;
/**
 * A test message waits for the relay's verdict: connection, TLS, authentication and the message itself, each
 * bounded on the server (10 s to connect, 30 s per command), so it may take longer than an ordinary request.
 */
export const MAIL_TEST_TIMEOUT_MS = 90_000;
export const CSRF_HEADER = 'X-CSRF-Token';

/** Cache tags shared by features. */
export const SESSION_TAG = 'Session';
export const SETUP_STATUS_TAG = 'SetupStatus';
export const MY_SESSIONS_TAG = 'MySessions';
export const USERS_TAG = 'Users';
export const GROUPS_TAG = 'Groups';
export const ROLES_TAG = 'Roles';
export const PROVIDERS_TAG = 'Providers';
export const MODELS_TAG = 'Models';
export const EMBEDDING_PROFILES_TAG = 'EmbeddingProfiles';
export const EMBEDDING_PROVIDERS_TAG = 'EmbeddingProviders';
export const EMBEDDING_MIGRATIONS_TAG = 'EmbeddingMigrations';
export const KNOWLEDGE_BASES_TAG = 'KnowledgeBases';
export const DOCUMENTS_TAG = 'Documents';
export const KB_ACCESS_TAG = 'KnowledgeBaseAccess';
export const ASSISTANTS_TAG = 'Assistants';
export const CONVERSATIONS_TAG = 'Conversations';
export const MESSAGES_TAG = 'Messages';
export const DATA_SOURCES_TAG = 'DataSources';
export const JOBS_TAG = 'Jobs';
export const MAIL_SETTINGS_TAG = 'MailSettings';
export const CONNECTORS_TAG = 'Connectors';
export const USAGE_LIMITS_TAG = 'UsageLimits';
export const USAGE_PRICES_TAG = 'UsagePrices';
export const USAGE_STATS_TAG = 'UsageStats';
export const NOTIFICATIONS_TAG = 'Notifications';

const rawBaseQuery = fetchBaseQuery({
  baseUrl: config.apiBaseUrl,
  // The session lives in an HttpOnly cookie set by the backend (ADR-013); the frontend never sees the token.
  credentials: 'include',
  timeout: REQUEST_TIMEOUT_MS,
  prepareHeaders: (headers, { getState, type }) => {
    headers.set('Accept', 'application/json, application/problem+json');
    const csrfToken = selectCsrfToken(getState());
    if (type === 'mutation' && csrfToken !== null) {
      headers.set(CSRF_HEADER, csrfToken);
    }
    return headers;
  },
});

/** Endpoints whose 401 is an expected answer, not "the session ended". */
const AUTH_PROBE_ENDPOINTS = new Set(['getSession', 'login', 'logout', 'initializeSetup', 'activate']);

/**
 * A 401 from any other request means the session expired or was revoked: refetch `/auth/me`, so the route
 * guard sends the user to the login page.
 */
const baseQueryWithSession: BaseQueryFn<string | FetchArgs, unknown, FetchBaseQueryError> = async (
  args,
  api,
  extraOptions,
) => {
  const result = await rawBaseQuery(args, api, extraOptions);
  if (result.error?.status === 401 && !AUTH_PROBE_ENDPOINTS.has(api.endpoint)) {
    api.dispatch(baseApi.util.invalidateTags([SESSION_TAG]));
  }
  return result;
};

/**
 * Single RTK Query API slice. Features add endpoints with `baseApi.injectEndpoints(...)` instead of creating
 * their own slices, so caching, middleware and error handling stay in one place.
 */
export const baseApi = createApi({
  reducerPath: 'api',
  baseQuery: baseQueryWithSession,
  tagTypes: [
    SESSION_TAG,
    SETUP_STATUS_TAG,
    MY_SESSIONS_TAG,
    USERS_TAG,
    GROUPS_TAG,
    ROLES_TAG,
    PROVIDERS_TAG,
    MODELS_TAG,
    EMBEDDING_PROFILES_TAG,
    EMBEDDING_PROVIDERS_TAG,
    EMBEDDING_MIGRATIONS_TAG,
    KNOWLEDGE_BASES_TAG,
    DOCUMENTS_TAG,
    KB_ACCESS_TAG,
    ASSISTANTS_TAG,
    CONVERSATIONS_TAG,
    MESSAGES_TAG,
    DATA_SOURCES_TAG,
    JOBS_TAG,
    MAIL_SETTINGS_TAG,
    CONNECTORS_TAG,
    USAGE_LIMITS_TAG,
    USAGE_PRICES_TAG,
    USAGE_STATS_TAG,
    NOTIFICATIONS_TAG,
  ],
  endpoints: () => ({}),
});

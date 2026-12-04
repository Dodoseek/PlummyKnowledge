import { baseApi, MAIL_TEST_TIMEOUT_MS, SESSION_TAG, SETUP_STATUS_TAG } from '../../shared/api/baseApi';
import { csrfTokenReceived } from '../../shared/auth/csrfSlice';
import { authApi, type Session } from '../auth/authApi';
import type { MailSettings, MailSettingsInput } from '../mail/mailTypes';

/** `GET /setup/status` — API_CONTRACTS.md §2.0. */
export interface SetupStatus {
  status: 'uninitialized' | 'initialized';
  web_setup_enabled: boolean;
}

export interface InitializeSetupRequest {
  bootstrap_token: string;
  admin: { email: string; display_name: string; password: string };
}

/** The setup wizard (API_CONTRACTS.md §2.0, ADR-028 §3): the bootstrap token goes in the body of every step. */
export type WizardStep = 'organization' | 'mail' | 'administrator' | 'verification';

export interface WizardState {
  step: WizardStep;
  organization_name: string | null;
  public_url: string | null;
  secrets_configured: boolean;
  mail: MailSettings;
  mail_verified: boolean;
  administrator: { email: string; display_name: string | null; locale: string | null } | null;
  code: {
    delivery: 'pending' | 'sent' | 'failed' | null;
    expires_at: string | null;
    attempts_left: number;
    resend_available_at: string | null;
  };
}

interface WithToken {
  bootstrap_token: string;
}

export interface AdministratorInput {
  email: string;
  display_name: string;
  password: string;
  /** The language picked in the wizard: the code is mailed in it, and it becomes the administrator's (ADR-029 §6). */
  locale: string;
}

function step(url: string, method: 'POST' | 'PUT', timeout?: number) {
  return (body: WithToken) => ({ url, method, body, ...(timeout === undefined ? {} : { timeout }) });
}

export const setupApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    getSetupStatus: build.query<SetupStatus, void>({
      query: () => '/setup/status',
      providesTags: [SETUP_STATUS_TAG],
    }),
    initializeSetup: build.mutation<Session, InitializeSetupRequest>({
      query: (body) => ({ url: '/setup/initialize', method: 'POST', body }),
      // 409 means someone else finished setup: the status must be refetched either way.
      invalidatesTags: (_result, error) =>
        error === undefined || ('status' in error && error.status === 409) ? [SETUP_STATUS_TAG] : [],
      async onQueryStarted(_arg, { dispatch, queryFulfilled }) {
        try {
          const { data } = await queryFulfilled;
          dispatch(csrfTokenReceived(data.csrf_token));
          void dispatch(authApi.util.upsertQueryData('getSession', undefined, data));
          dispatch(baseApi.util.invalidateTags([SESSION_TAG]));
        } catch {
          // The page shows the error.
        }
      },
    }),
    // Mutations, not queries: the token is a secret and the state must never be served from a cache.
    getWizardState: build.mutation<WizardState, WithToken>({ query: step('/setup/wizard', 'POST') }),
    setOrganization: build.mutation<WizardState, WithToken & { name: string }>({
      query: step('/setup/organization', 'PUT'),
    }),
    saveWizardMail: build.mutation<WizardState, WithToken & MailSettingsInput>({
      query: step('/setup/mail', 'PUT'),
    }),
    testWizardMail: build.mutation<WizardState, WithToken & { send_to: string; locale: string }>({
      query: step('/setup/mail/test', 'POST', MAIL_TEST_TIMEOUT_MS),
    }),
    setAdministrator: build.mutation<WizardState, WithToken & AdministratorInput>({
      query: step('/setup/administrator', 'PUT'),
    }),
    resendSetupCode: build.mutation<WizardState, WithToken>({
      query: step('/setup/administrator/code', 'POST'),
    }),
    completeSetup: build.mutation<Session, WithToken & { code: string }>({
      query: step('/setup/complete', 'POST'),
      invalidatesTags: (_result, error) =>
        error === undefined || ('status' in error && error.status === 409) ? [SETUP_STATUS_TAG] : [],
      async onQueryStarted(_arg, { dispatch, queryFulfilled }) {
        try {
          const { data } = await queryFulfilled;
          dispatch(csrfTokenReceived(data.csrf_token));
          void dispatch(authApi.util.upsertQueryData('getSession', undefined, data));
          dispatch(baseApi.util.invalidateTags([SESSION_TAG]));
        } catch {
          // The page shows the error.
        }
      },
    }),
  }),
});

export const {
  useGetSetupStatusQuery,
  useInitializeSetupMutation,
  useGetWizardStateMutation,
  useSetOrganizationMutation,
  useSaveWizardMailMutation,
  useTestWizardMailMutation,
  useSetAdministratorMutation,
  useResendSetupCodeMutation,
  useCompleteSetupMutation,
} = setupApi;

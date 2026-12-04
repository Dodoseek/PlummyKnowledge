import { baseApi, MAIL_SETTINGS_TAG } from '../../shared/api/baseApi';
import type { MailSettings, MailSettingsInput } from './mailTypes';

/** Mail settings of the administration (API_CONTRACTS.md §2.18): permission `system.mail.manage`. */
export const mailApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    getMailSettings: build.query<MailSettings, undefined>({
      query: () => '/mail/settings',
      providesTags: [MAIL_SETTINGS_TAG],
    }),
    // The administrator's own password confirms the change (ADR-028 §2).
    updateMailSettings: build.mutation<MailSettings, MailSettingsInput & { current_password: string }>({
      query: (body) => ({ url: '/mail/settings', method: 'PUT', body }),
      invalidatesTags: [MAIL_SETTINGS_TAG],
    }),
    testMail: build.mutation<MailSettings, { send_to: string }>({
      query: (body) => ({ url: '/mail/test', method: 'POST', body }),
      invalidatesTags: [MAIL_SETTINGS_TAG],
    }),
  }),
});

export const { useGetMailSettingsQuery, useUpdateMailSettingsMutation, useTestMailMutation } = mailApi;

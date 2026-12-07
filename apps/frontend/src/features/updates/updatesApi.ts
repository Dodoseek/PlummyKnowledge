import { baseApi } from '../../shared/api/baseApi';

/** `GET /api/v1/system/updates` — API_CONTRACTS.md §2.17, ADR-041 §7. */
export interface UpdateStatus {
  current_version: string;
  /** UPDATE_CHECK_ENABLED: without it the server never asks GitHub. */
  check_enabled: boolean;
  checked_at: string | null;
  latest: { version: string; published_at: string | null; release_url: string } | null;
  update_available: boolean;
  major_upgrade: boolean;
  last_error: 'egress_denied' | 'unavailable' | 'rate_limited' | 'invalid_response' | null;
}

export const updatesApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    getUpdateStatus: build.query<UpdateStatus, void>({
      query: () => '/system/updates',
      // The server checks a few times a day; one request per session is enough.
      keepUnusedDataFor: 60 * 60,
    }),
  }),
});

export const { useGetUpdateStatusQuery } = updatesApi;

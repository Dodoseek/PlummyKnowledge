import { baseApi, NOTIFICATIONS_TAG } from '../../shared/api/baseApi';

/** API_CONTRACTS.md §2.19: one's own notifications (ADR-031 §9); the user comes from the session only. */
export type NotificationKind = 'usage_limit_threshold' | 'usage_limit_reached' | 'billing_sync_failed';

export interface LimitNotificationParams {
  limit_id: string;
  scope: 'instance' | 'provider' | 'assistant' | 'user';
  scope_id: string | null;
  threshold: number;
  used_percent: number;
  spent: string;
  amount: string;
  currency: string;
  /** The first day of the month (UTC). */
  month: string;
  hard: boolean;
}

export interface BillingNotificationParams {
  provider_id: string;
  failures: number;
  error_code: string | null;
}

export interface AppNotification {
  id: string;
  /** A newer backend may send a kind this version does not know: it is shown generically. */
  kind: NotificationKind | (string & {});
  params: Partial<LimitNotificationParams & BillingNotificationParams>;
  created_at: string;
  read_at: string | null;
}

/** How often the bell looks for new notifications: limits are checked every 5 minutes. */
export const UNREAD_POLL_MS = 5 * 60 * 1000;

export const notificationsApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    getUnreadCount: build.query<{ unread: number }, void>({
      query: () => '/me/notifications/unread-count',
      providesTags: [NOTIFICATIONS_TAG],
    }),
    listNotifications: build.query<
      { items: AppNotification[]; next_cursor: string | null },
      { limit: number }
    >({
      query: ({ limit }) => ({ url: '/me/notifications', params: { limit } }),
      providesTags: [NOTIFICATIONS_TAG],
    }),
    markNotificationRead: build.mutation<null, string>({
      query: (id) => ({ url: `/me/notifications/${encodeURIComponent(id)}/read`, method: 'POST' }),
      invalidatesTags: [NOTIFICATIONS_TAG],
    }),
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    markAllNotificationsRead: build.mutation<{ marked: number }, void>({
      query: () => ({ url: '/me/notifications/read-all', method: 'POST' }),
      invalidatesTags: [NOTIFICATIONS_TAG],
    }),
  }),
});

export const {
  useGetUnreadCountQuery,
  useListNotificationsQuery,
  useMarkNotificationReadMutation,
  useMarkAllNotificationsReadMutation,
} = notificationsApi;

import { baseApi, USAGE_LIMITS_TAG, USAGE_PRICES_TAG, USAGE_STATS_TAG } from '../../shared/api/baseApi';

/**
 * DTOs of API_CONTRACTS.md §2.19 (ADR-031). Money is a decimal string in USD (`"0.000675000000"`): it is shown as
 * is, never summed or rounded through a float.
 */
export type Money = string;
export type CostSource = 'billed' | 'estimate' | 'mixed';
export type UsageInterval = 'auto' | 'hour' | 'day' | 'week' | 'month';
/** Dimensions of a chart: few enough values for one line each. */
export type SeriesGroup = 'provider' | 'model' | 'operation' | 'status' | 'error_code';
export type BreakdownGroup = SeriesGroup | 'assistant' | 'user' | 'knowledge_base';
export type UsageOperation =
  | 'chat_answer'
  | 'conversation_title'
  | 'query_embedding'
  | 'document_embedding'
  | 'embedding_profile_test'
  | 'evaluation';

export type UsageStatus = 'succeeded' | 'failed' | 'cancelled';

export const USAGE_OPERATIONS: UsageOperation[] = [
  'chat_answer',
  'conversation_title',
  'query_embedding',
  'document_embedding',
  'embedding_profile_test',
  'evaluation',
];

export interface UsageTotals {
  requests: number;
  errors: number;
  tokens_unknown: number;
  /** Every input token, cached ones included. */
  input_tokens: number;
  cached_input_tokens: number;
  cache_write_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  compute_ms: number;
  cost_estimate: Money;
  /** `null` when no billed amount applies (a filter other than the provider, hourly buckets). */
  cost_billed: Money | null;
  cost_total: Money;
  cost_source: CostSource;
  cached_savings: Money;
}

export interface BillingState {
  provider_id: string;
  scope: string;
  status: string | null;
  last_sync_at: string | null;
  data_complete_until: string | null;
  error_code: string | null;
}

export interface Completeness {
  currency: string;
  tokens_unknown_share: number;
  unpriced_token_share: number;
  billing: BillingState[];
}

export interface PeriodTotals {
  from: string;
  to: string;
  totals: UsageTotals;
}

export interface UsageSummary {
  current: PeriodTotals;
  previous: PeriodTotals;
  completeness: Completeness;
}

/** Only the requested metrics are present in `values`. */
export interface UsagePoint {
  bucket_start: string;
  source: CostSource;
  values: Partial<Record<keyof UsageTotals, number | Money | null>>;
}

export interface UsageSeries {
  /** `null` for the whole (ungrouped) series. */
  group: string | null;
  /** A provider, user or assistant name; `null` when deleted or not a named object. */
  label: string | null;
  points: UsagePoint[];
}

export interface UsageTimeseries {
  from: string;
  to: string;
  interval: Exclude<UsageInterval, 'auto'>;
  group_by: SeriesGroup | null;
  series: UsageSeries[];
  previous: UsageSeries[] | null;
  completeness: Completeness;
}

export interface BreakdownItem {
  /** `null` for the "everything else" row. */
  key: string | null;
  label: string | null;
  other: boolean;
  totals: UsageTotals;
  /** Estimate for the current calendar month. */
  month_cost: Money;
  /** Daily estimate over the last ≤ 31 days of the period. */
  sparkline: Money[];
}

export interface UsageBreakdown {
  from: string;
  to: string;
  group_by: BreakdownGroup;
  items: BreakdownItem[];
  completeness: Completeness;
}

export type LimitScope = 'instance' | 'provider' | 'assistant' | 'user';

export interface UsageLimit {
  id: string;
  scope: LimitScope;
  scope_id: string | null;
  period: string;
  amount: Money;
  currency: string;
  hard: boolean;
  thresholds: number[];
  notify_email: boolean;
  /** This calendar month (UTC), by the estimated cost. */
  spent: Money;
  used_percent: number;
  created_at: string;
  updated_at: string;
}

/** Filters of every statistics request; each list goes out comma-separated. */
export interface UsageFilters {
  provider_id?: string[];
  provider_type?: string[];
  status?: UsageStatus[];
  model_id?: string[];
  assistant_id?: string[];
  user_id?: string[];
  knowledge_base_id?: string[];
  operation?: UsageOperation[];
}

export interface UsagePeriod {
  /** Dates in UTC, `to` inclusive. */
  from: string;
  to: string;
}

export type StatsParams = UsagePeriod & UsageFilters;

export interface TimeseriesParams extends StatsParams {
  interval: UsageInterval;
  group_by?: SeriesGroup;
  metrics?: (keyof UsageTotals)[];
  compare?: 'previous';
}

export interface BreakdownParams extends StatsParams {
  group_by: BreakdownGroup;
  limit?: number;
}

export interface EventsParams extends StatsParams {
  cursor?: string;
  limit?: number;
}

/** One provider call: counters and whom it served, never any text. */
export interface UsageEvent {
  id: string;
  occurred_at: string;
  operation: string;
  status: UsageStatus;
  provider_id: string | null;
  provider_type: string;
  model_id: string;
  user_id: string | null;
  assistant_id: string | null;
  conversation_id: string | null;
  knowledge_base_id: string | null;
  document_id: string | null;
  input_tokens: number | null;
  cached_input_tokens: number | null;
  cache_write_tokens: number | null;
  output_tokens: number | null;
  reasoning_tokens: number | null;
  compute_ms: number | null;
  tokens_unknown: boolean;
  error_code: string | null;
  /** `null`: no price covered the model when the call was made. */
  estimated_cost: Money | null;
  price_id: string | null;
}

export type PriceMatch = 'exact' | 'prefix' | 'any';

/** A row of the price list, per million tokens; `null` parts are priced as input. */
export interface ModelPrice {
  id: string;
  provider_type: string;
  model_id: string;
  match: PriceMatch;
  min_prompt_tokens: number;
  input_per_mtok: Money;
  cached_input_per_mtok: Money | null;
  cache_write_per_mtok: Money | null;
  output_per_mtok: Money | null;
  currency: string;
  effective_from: string;
  effective_to: string | null;
  source: 'builtin' | 'admin';
}

/** A model with calls of the last 90 days that no price covers. */
export interface UnpricedModel {
  provider_type: string;
  model_id: string;
  events: number;
  input_tokens: number;
  output_tokens: number;
  last_seen_at: string;
}

/** Parts of a price per million tokens; a missing part becomes `null` (priced as input). */
export interface PriceParts {
  input_per_mtok: Money;
  cached_input_per_mtok?: Money | null;
  cache_write_per_mtok?: Money | null;
  output_per_mtok?: Money | null;
  /** From now when left out; an earlier start than the current row's is `409 price_conflict`. */
  effective_from?: string;
}

export interface PriceBody extends PriceParts {
  provider_type: string;
  model_id: string;
  match?: PriceMatch;
}

/** A cost recalculation in `/jobs?type=usage`. */
export interface UsageJob {
  id: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed';
  period_from: string;
  period_to: string;
  events_updated: number;
  error_code: string | null;
}

export interface PriceList {
  items: ModelPrice[];
  unpriced: UnpricedModel[];
}

/** Query parameters as the API reads them: lists comma-separated, empty values left out. */
export function toQuery(params: object): Record<string, string | number> {
  const query: Record<string, string | number> = {};
  for (const [name, value] of Object.entries(params) as [string, unknown][]) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) {
      if (value.length > 0) query[name] = value.join(',');
    } else if (typeof value === 'string' || typeof value === 'number') {
      query[name] = value;
    }
  }
  return query;
}

/** What a limit can change after it is set (API_CONTRACTS §2.19); its scope stays. */
export interface UsageLimitChanges {
  amount?: Money;
  hard?: boolean;
  thresholds?: number[];
  notify_email?: boolean;
}

export interface UsageLimitBody extends UsageLimitChanges {
  scope: LimitScope;
  scope_id?: string;
  amount: Money;
}

/** The tag id of the chat's limit indicator: refreshed after every answer (ADR-038). */
export const CHAT_LIMITS = 'CHAT';

/** A limit a chat message would be checked against (`GET /me/usage/limits`, ADR-038 §3). Amounts only for
 * one's own limit or with `usage.read`. */
export interface ChatLimit {
  scope: LimitScope;
  period: 'month';
  hard: boolean;
  used_percent: number;
  resets_at: string;
  amount: Money | null;
  spent: Money | null;
  currency: string | null;
}

export const usageApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    getUsageSummary: build.query<UsageSummary, StatsParams>({
      query: (params) => ({ url: '/usage/summary', params: toQuery(params) }),
      providesTags: [USAGE_STATS_TAG],
    }),
    getUsageTimeseries: build.query<UsageTimeseries, TimeseriesParams>({
      query: (params) => ({ url: '/usage/timeseries', params: toQuery(params) }),
      providesTags: [USAGE_STATS_TAG],
    }),
    getUsageBreakdown: build.query<UsageBreakdown, BreakdownParams>({
      query: (params) => ({ url: '/usage/breakdown', params: toQuery(params) }),
      providesTags: [USAGE_STATS_TAG],
    }),
    listUsageEvents: build.query<{ items: UsageEvent[]; next_cursor: string | null }, EventsParams>({
      query: (params) => ({ url: '/usage/events', params: toQuery(params) }),
      providesTags: [USAGE_STATS_TAG],
    }),
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    getUsagePrices: build.query<PriceList, void>({
      query: () => '/usage/prices',
      providesTags: [USAGE_PRICES_TAG],
    }),
    createUsagePrice: build.mutation<ModelPrice, PriceBody>({
      query: (body) => ({ url: '/usage/prices', method: 'POST', body }),
      invalidatesTags: [USAGE_PRICES_TAG],
    }),
    updateUsagePrice: build.mutation<ModelPrice, { id: string; parts: PriceParts }>({
      query: ({ id, parts }) => ({
        url: `/usage/prices/${encodeURIComponent(id)}`,
        method: 'PATCH',
        body: parts,
      }),
      invalidatesTags: [USAGE_PRICES_TAG],
    }),
    recalculateUsageCosts: build.mutation<UsageJob, UsagePeriod>({
      query: (period) => ({ url: '/usage/prices/recalculate', method: 'POST', body: period }),
    }),
    getMyUsageSummary: build.query<UsageSummary & { limit: UsageLimit | null }, UsagePeriod>({
      query: (period) => ({ url: '/me/usage/summary', params: toQuery(period) }),
    }),
    getMyUsageTimeseries: build.query<
      UsageTimeseries,
      UsagePeriod & { interval: UsageInterval; metrics: (keyof UsageTotals)[] }
    >({
      query: (params) => ({ url: '/me/usage/timeseries', params: toQuery(params) }),
    }),
    getMyUsageBreakdown: build.query<
      UsageBreakdown,
      UsagePeriod & { group_by: 'assistant' | 'model'; limit: number }
    >({
      query: (params) => ({
        url: '/me/usage/breakdown',
        params: toQuery(params),
      }),
    }),
    getChatLimits: build.query<{ items: ChatLimit[] }, { assistantId: string; modelConfigId?: string }>({
      query: ({ assistantId, modelConfigId }) => ({
        url: '/me/usage/limits',
        params: {
          assistant_id: assistantId,
          ...(modelConfigId !== undefined && {
            model_config_id: modelConfigId,
          }),
        },
      }),
      providesTags: [USAGE_LIMITS_TAG, { type: USAGE_LIMITS_TAG, id: CHAT_LIMITS }],
    }),
    getUsageJob: build.query<UsageJob, string>({
      query: (id) => `/jobs/usage/${encodeURIComponent(id)}`,
    }),
    // eslint-disable-next-line @typescript-eslint/no-invalid-void-type
    listUsageLimits: build.query<{ items: UsageLimit[] }, void>({
      query: () => '/usage/limits',
      providesTags: [USAGE_LIMITS_TAG],
    }),
    createUsageLimit: build.mutation<UsageLimit, UsageLimitBody>({
      query: (body) => ({ url: '/usage/limits', method: 'POST', body }),
      invalidatesTags: [USAGE_LIMITS_TAG],
    }),
    updateUsageLimit: build.mutation<UsageLimit, { id: string; changes: UsageLimitChanges }>({
      query: ({ id, changes }) => ({
        url: `/usage/limits/${encodeURIComponent(id)}`,
        method: 'PATCH',
        body: changes,
      }),
      invalidatesTags: [USAGE_LIMITS_TAG],
    }),
    deleteUsageLimit: build.mutation<null, string>({
      query: (id) => ({ url: `/usage/limits/${encodeURIComponent(id)}`, method: 'DELETE' }),
      invalidatesTags: [USAGE_LIMITS_TAG],
    }),
  }),
});

export const {
  useGetUsageSummaryQuery,
  useGetUsageTimeseriesQuery,
  useGetUsageBreakdownQuery,
  useListUsageEventsQuery,
  useGetUsagePricesQuery,
  useCreateUsagePriceMutation,
  useUpdateUsagePriceMutation,
  useRecalculateUsageCostsMutation,
  useGetUsageJobQuery,
  useGetMyUsageSummaryQuery,
  useGetMyUsageTimeseriesQuery,
  useGetMyUsageBreakdownQuery,
  useGetChatLimitsQuery,
  useListUsageLimitsQuery,
  useCreateUsageLimitMutation,
  useUpdateUsageLimitMutation,
  useDeleteUsageLimitMutation,
} = usageApi;

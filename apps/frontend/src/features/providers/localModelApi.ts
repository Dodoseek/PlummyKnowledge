import {
  baseApi,
  EMBEDDING_PROFILES_TAG,
  EMBEDDING_PROVIDERS_TAG,
  PROVIDERS_TAG,
} from '../../shared/api/baseApi';
import type { ProviderType } from './providersApi';

/** DTOs of API_CONTRACTS.md §2.22: the model of new knowledge bases and the optional local BGE-M3 (ADR-043). */
export type InstallationStatus =
  'not_downloaded' | 'downloading' | 'verifying' | 'installed' | 'deleting' | 'error';
export type RuntimeStatus = 'unloaded' | 'loading' | 'ready' | 'unloading' | 'error';

export interface LocalModel {
  name: string;
  description: string;
  repository: string;
  revision: string;
  license: string;
  languages: string;
  dimensions: number;
  max_sequence_length: number;
  installation_status: InstallationStatus;
  stage: string | null;
  downloaded_bytes: number;
  download_size: number;
  progress_percent: number;
  disk_usage: number | null;
  installed_at: string | null;
  error: string | null;
  service_available: boolean;
  /** `null` while the service of the model is not running. */
  runtime_status: RuntimeStatus | null;
  runtime_error: string | null;
  is_loaded: boolean;
  device: string | null;
  /** Measured by the service; `null` where it cannot be measured. */
  memory_usage: number | null;
  last_used_at: string | null;
  active_requests: number;
  queued_requests: number;
  is_active: boolean;
  is_default: boolean;
  knowledge_bases: number;
  migrating: boolean;
  embedding_profile_id: string | null;
  batch_size: number;
  max_tokens: number;
  auto_unload_timeout: number;
  auto_unload_managed: boolean;
}

export interface EmbeddingProviderOption {
  embedding_profile_id: string;
  name: string;
  provider_id: string;
  provider_name: string;
  provider_type: ProviderType;
  provider_enabled: boolean;
  model_id: string;
  dimensions: number;
  is_default: boolean;
  knowledge_bases: number;
}

export interface EmbeddingProviders {
  items: EmbeddingProviderOption[];
  default_embedding_profile_id: string | null;
  bge_m3: LocalModel;
}

export type EmbeddingChoice = { provider: 'bge-m3' } | { embedding_profile_id: string | null };

export interface LocalModelSettings {
  batch_size?: number;
  max_tokens?: number;
  auto_unload_timeout?: number;
}

export interface LocalModelTest {
  status: 'ok' | 'failed';
  latency_ms: number;
  dimensions: number | null;
  error: string | null;
}

/** Unloading waits for the running requests; a check loads the model first, slowly on a busy CPU. */
const UNLOAD_TIMEOUT_MS = 60_000;
const TEST_TIMEOUT_MS = 6 * 60_000;

const PATH = '/settings/embedding-providers';
const MODEL = `${PATH}/bge-m3`;

export const localModelApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    getEmbeddingProviders: build.query<EmbeddingProviders, undefined>({
      query: () => PATH,
      providesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    chooseEmbeddingProvider: build.mutation<EmbeddingProviders, EmbeddingChoice>({
      query: (body) => ({ url: `${PATH}/active`, method: 'PUT', body }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG, EMBEDDING_PROFILES_TAG, PROVIDERS_TAG],
    }),
    downloadLocalModel: build.mutation<LocalModel, undefined>({
      query: () => ({ url: `${MODEL}/download`, method: 'POST' }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    cancelLocalModelDownload: build.mutation<LocalModel, undefined>({
      query: () => ({ url: `${MODEL}/download/cancel`, method: 'POST' }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    updateLocalModelSettings: build.mutation<LocalModel, LocalModelSettings>({
      query: (body) => ({ url: `${MODEL}/settings`, method: 'PATCH', body }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    loadLocalModel: build.mutation<LocalModel, undefined>({
      query: () => ({ url: `${MODEL}/load`, method: 'POST' }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    unloadLocalModel: build.mutation<LocalModel, undefined>({
      query: () => ({ url: `${MODEL}/unload`, method: 'POST', timeout: UNLOAD_TIMEOUT_MS }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    testLocalModel: build.mutation<LocalModelTest, undefined>({
      query: () => ({ url: `${MODEL}/test`, method: 'POST', timeout: TEST_TIMEOUT_MS }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
    deleteLocalModel: build.mutation<LocalModel, undefined>({
      query: () => ({ url: MODEL, method: 'DELETE' }),
      invalidatesTags: [EMBEDDING_PROVIDERS_TAG],
    }),
  }),
});

export const {
  useGetEmbeddingProvidersQuery,
  useChooseEmbeddingProviderMutation,
  useDownloadLocalModelMutation,
  useCancelLocalModelDownloadMutation,
  useUpdateLocalModelSettingsMutation,
  useLoadLocalModelMutation,
  useUnloadLocalModelMutation,
  useTestLocalModelMutation,
  useDeleteLocalModelMutation,
} = localModelApi;

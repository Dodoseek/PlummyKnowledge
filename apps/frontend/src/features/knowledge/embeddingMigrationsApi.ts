import { baseApi, EMBEDDING_MIGRATIONS_TAG, EMBEDDING_PROVIDERS_TAG } from '../../shared/api/baseApi';
import type { Page } from '../admin/adminApi';

/** DTOs of API_CONTRACTS.md §2.21: moving knowledge bases to another embedding model (ADR-042). */
export interface EmbeddingMigration {
  id: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  target_profile_id: string;
  knowledge_bases: { id: string; name: string; previous_profile_id: string }[];
  progress: {
    documents_total: number;
    documents_ready: number;
    documents_failed: number;
    failed_documents: { document_id: string; filename: string; job_id: string; error_code: string | null }[];
  } | null;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
}

const path = (id: string) => `/embedding-migrations/${encodeURIComponent(id)}`;

export const embeddingMigrationsApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    listRunningMigrations: build.query<Page<EmbeddingMigration>, undefined>({
      query: () => ({ url: '/embedding-migrations', params: { status: 'running', limit: 100 } }),
      providesTags: [EMBEDDING_MIGRATIONS_TAG],
    }),
    getEmbeddingMigration: build.query<EmbeddingMigration, string>({
      query: (id) => path(id),
      providesTags: [EMBEDDING_MIGRATIONS_TAG],
    }),
    startEmbeddingMigration: build.mutation<
      EmbeddingMigration,
      { target_profile_id: string; knowledge_base_ids: string[] }
    >({
      query: (body) => ({ url: '/embedding-migrations', method: 'POST', body }),
      invalidatesTags: [EMBEDDING_MIGRATIONS_TAG, EMBEDDING_PROVIDERS_TAG],
    }),
    retryEmbeddingMigration: build.mutation<EmbeddingMigration, string>({
      query: (id) => ({ url: `${path(id)}/retry`, method: 'POST' }),
      invalidatesTags: [EMBEDDING_MIGRATIONS_TAG],
    }),
    cancelEmbeddingMigration: build.mutation<EmbeddingMigration, string>({
      query: (id) => ({ url: `${path(id)}/cancel`, method: 'POST' }),
      invalidatesTags: [EMBEDDING_MIGRATIONS_TAG, EMBEDDING_PROVIDERS_TAG],
    }),
  }),
});

export const {
  useListRunningMigrationsQuery,
  useGetEmbeddingMigrationQuery,
  useStartEmbeddingMigrationMutation,
  useRetryEmbeddingMigrationMutation,
  useCancelEmbeddingMigrationMutation,
} = embeddingMigrationsApi;

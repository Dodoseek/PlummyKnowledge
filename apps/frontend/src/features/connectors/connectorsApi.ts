import { baseApi, CONNECTORS_TAG, DATA_SOURCES_TAG } from '../../shared/api/baseApi';

export type ConnectorType = 'google_drive' | 'microsoft_365' | 'yandex_disk';

/** One connector's OAuth client (API_CONTRACTS.md §2.19, ADR-034). Never the client secret. */
export interface ConnectorSettings {
  type: ConnectorType;
  source: 'server' | 'database' | null;
  configured: boolean;
  client_id: string | null;
  tenant_id: string | null;
  client_secret_configured: boolean;
  redirect_uri: string | null;
  public_url_configured: boolean;
  updated_at: string | null;
}

export interface ConnectorSettingsInput {
  client_id: string;
  tenant_id?: string;
  /** Omitted: keep the stored secret (only while the client and tenant stay the same). */
  client_secret?: string;
  current_password: string;
}

/** Settings → External sources: permission `system.connectors.manage`. */
export const connectorsApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    listConnectors: build.query<ConnectorSettings[], undefined>({
      query: () => '/connectors',
      transformResponse: (response: { items: ConnectorSettings[] }) => response.items,
      providesTags: [CONNECTORS_TAG],
    }),
    // A new client revokes the connections of its sources (ADR-034 §2): the sources are refetched.
    updateConnector: build.mutation<ConnectorSettings, { type: ConnectorType } & ConnectorSettingsInput>({
      query: ({ type, ...body }) => ({ url: `/connectors/${type}`, method: 'PUT', body }),
      invalidatesTags: [CONNECTORS_TAG, DATA_SOURCES_TAG],
    }),
    deleteConnector: build.mutation<ConnectorSettings, { type: ConnectorType; current_password: string }>({
      query: ({ type, ...body }) => ({ url: `/connectors/${type}/delete`, method: 'POST', body }),
      invalidatesTags: [CONNECTORS_TAG, DATA_SOURCES_TAG],
    }),
  }),
});

export const { useListConnectorsQuery, useUpdateConnectorMutation, useDeleteConnectorMutation } =
  connectorsApi;

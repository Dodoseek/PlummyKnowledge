import { useListEmbeddingProfilesQuery, useListProvidersQuery } from '../providers/providersApi';
import { EMBEDDING_PROVIDER_TYPES } from '../providers/providersApi';
import { useListChatModelsQuery } from './assistantsApi';

/** What an assistant still needs, and where each missing piece is set up. */
export interface SetupStatus {
  isLoading: boolean;
  isError: boolean;
  missingChat: boolean;
  missingSearch: boolean;
  /** The page that adds a chat model: the only provider's own page, else the providers list. */
  chatTarget: string;
  /** Adding an OpenAI or Ollama provider sets search up; with one already there, the profiles page. */
  searchTarget: string;
}

export function useSetupStatus({ skip = false }: { skip?: boolean } = {}): SetupStatus {
  const providers = useListProvidersQuery({}, { skip });
  const models = useListChatModelsQuery(undefined, { skip });
  const profiles = useListEmbeddingProfilesQuery({}, { skip });
  const providerItems = providers.data?.items ?? [];
  const enabledProviders = providerItems.filter((provider) => provider.enabled);
  const onlyProvider = enabledProviders.length === 1 ? enabledProviders[0] : undefined;
  const canEmbed = enabledProviders.some((provider) =>
    EMBEDDING_PROVIDER_TYPES.includes(provider.provider_type),
  );
  return {
    isLoading: providers.isLoading || models.isLoading || profiles.isLoading,
    isError: providers.isError || models.isError || profiles.isError,
    missingChat: !(models.data ?? []).some((option) => option.model.enabled && option.provider.enabled),
    missingSearch: !(profiles.data?.items ?? []).some((profile) => profile.status === 'active'),
    chatTarget: onlyProvider !== undefined ? `/admin/providers/${onlyProvider.id}` : '/admin/providers',
    searchTarget: canEmbed ? '/admin/embedding-profiles' : '/admin/providers',
  };
}

import { useCallback } from 'react';

import { useI18n } from '../../i18n/context';
import { presetsFor } from './embeddingPresets';
import type { StandardChatModelOutcome } from './standardChatModel';
import {
  useCreateEmbeddingProfileMutation,
  useLazyListEmbeddingProfilesQuery,
  useTestEmbeddingProfileMutation,
  type Provider,
  type TestError,
} from './providersApi';

/**
 * What became of the "standard search" profile set up right after a provider was added. Administrators who
 * do not know what an embedding profile is never have to create one: the first OpenAI or Ollama provider
 * gets one with the balanced preset, tested at once.
 */
export type StandardProfileOutcome =
  | { kind: 'ready'; name: string }
  | { kind: 'needsModel'; name: string; command: string }
  | { kind: 'failed'; name: string; error: TestError | null }
  | { kind: 'notCreated' };

/** Navigation state of the new provider's page: what was set up for it. */
export interface StandardProfileState {
  standardChatModel?: StandardChatModelOutcome;
  standardProfile?: StandardProfileOutcome;
}

/**
 * Returns a function that creates and tests the standard profile for a new provider, or resolves to
 * `undefined` when none is needed (the provider has no presets, or an active profile already exists).
 * It never throws: adding the provider has already succeeded and must not look failed.
 */
export function useStandardProfileSetup(): (
  provider: Provider,
) => Promise<StandardProfileOutcome | undefined> {
  const { t } = useI18n();
  const [listProfiles] = useLazyListEmbeddingProfilesQuery();
  const [createProfile] = useCreateEmbeddingProfileMutation();
  const [testProfile] = useTestEmbeddingProfileMutation();

  return useCallback(
    async (provider: Provider) => {
      const preset = presetsFor(provider.provider_type)?.balanced;
      if (preset === undefined) return undefined;
      try {
        const existing = await listProfiles({}).unwrap();
        if (existing.items.some((profile) => profile.status === 'active')) return undefined;
      } catch {
        return undefined; // Unknown: better no profile than a duplicate.
      }
      const body = {
        provider_id: provider.id,
        model_id: preset.modelId,
        dimensions: preset.dimensions,
        distance_metric: preset.metric,
        normalize: preset.normalize,
      };
      let profile;
      for (const name of [t('profiles.defaultName'), `${t('profiles.defaultName')} · ${provider.name}`]) {
        try {
          profile = await createProfile({ ...body, name }).unwrap();
          break;
        } catch {
          // A retired profile may hold the name: try the provider's.
        }
      }
      if (profile === undefined) return { kind: 'notCreated' };
      try {
        const result = await testProfile(profile.id).unwrap();
        if (result.status === 'ok') return { kind: 'ready', name: profile.name };
        if (provider.provider_type === 'ollama') {
          return { kind: 'needsModel', name: profile.name, command: `ollama pull ${preset.modelId}` };
        }
        return { kind: 'failed', name: profile.name, error: result.error };
      } catch {
        return { kind: 'failed', name: profile.name, error: null };
      }
    },
    [t, listProfiles, createProfile, testProfile],
  );
}

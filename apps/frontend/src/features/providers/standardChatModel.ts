import { useCallback } from 'react';

import { chatPresetsFor } from './chatPresets';
import {
  useCreateModelMutation,
  useTestProviderMutation,
  type Provider,
  type TestError,
} from './providersApi';

/**
 * What became of the recommended chat model added right after a provider was created, so that an assistant can
 * be made at once. The connection test lists the provider's models: a recommendation missing from it is added
 * anyway and reported (Ollama needs a pull, a cloud catalogue may have moved on).
 */
export type StandardChatModelOutcome =
  | { kind: 'ready'; model: string }
  | { kind: 'needsPull'; model: string; command: string }
  | { kind: 'notListed'; model: string }
  | { kind: 'testFailed'; model: string; error: TestError | null }
  | { kind: 'notAdded' };

/**
 * Returns a function that adds and checks the best-value chat model of a new provider, or resolves to
 * `undefined` when the provider type has no recommendations. It never throws.
 */
export function useStandardChatModelSetup(): (
  provider: Provider,
) => Promise<StandardChatModelOutcome | undefined> {
  const [createModel] = useCreateModelMutation();
  const [testProvider] = useTestProviderMutation();

  return useCallback(
    async (provider: Provider) => {
      const preset = chatPresetsFor(provider.provider_type)?.balanced;
      if (preset === undefined) return undefined;
      try {
        await createModel({
          providerId: provider.id,
          model_id: preset.modelId,
          display_name: preset.displayName,
        }).unwrap();
      } catch {
        return { kind: 'notAdded' };
      }
      const model = preset.displayName;
      try {
        const result = await testProvider(provider.id).unwrap();
        if (result.status !== 'ok') return { kind: 'testFailed', model, error: result.error };
        if (result.models.length === 0 || result.models.includes(preset.modelId)) {
          return { kind: 'ready', model };
        }
        if (provider.provider_type === 'ollama') {
          return { kind: 'needsPull', model, command: `ollama pull ${preset.modelId}` };
        }
        return { kind: 'notListed', model };
      } catch {
        return { kind: 'testFailed', model, error: null };
      }
    },
    [createModel, testProvider],
  );
}

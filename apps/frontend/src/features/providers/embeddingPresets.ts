import type { MessageKey } from '../../i18n/catalogs';
import type { DistanceMetric, ProviderType } from './providersApi';

/**
 * Ready-made embedding profiles: the administrator picks a tier instead of looking up a model's vector size.
 * The dimension is the model's own (checked by "Test" after creation); cosine on normalized vectors suits all
 * of them. An OpenAI-compatible server can run any model, so it has no presets.
 */
export type PresetTier = 'economy' | 'balanced' | 'quality';

export const PRESET_TIERS: PresetTier[] = ['economy', 'balanced', 'quality'];

export interface EmbeddingPreset {
  modelId: string;
  dimensions: number;
  metric: DistanceMetric;
  normalize: boolean;
  /** Price, quality and languages in a sentence. */
  note: MessageKey;
}

const preset = (modelId: string, dimensions: number, note: MessageKey): EmbeddingPreset => ({
  modelId,
  dimensions,
  metric: 'cosine',
  normalize: true,
  note,
});

export const EMBEDDING_PRESETS: Partial<Record<ProviderType, Record<PresetTier, EmbeddingPreset>>> = {
  openai: {
    // text-embedding-3-small is both the cheapest and the best value of OpenAI's embedding models.
    economy: preset('text-embedding-3-small', 1536, 'preset.openai.small'),
    balanced: preset('text-embedding-3-small', 1536, 'preset.openai.small'),
    quality: preset('text-embedding-3-large', 3072, 'preset.openai.large'),
  },
  ollama: {
    economy: preset('nomic-embed-text', 768, 'preset.ollama.nomic'),
    balanced: preset('bge-m3', 1024, 'preset.ollama.bgeM3'),
    quality: preset('qwen3-embedding:4b', 2560, 'preset.ollama.qwen3'),
  },
};

export function presetsFor(type: ProviderType | undefined): Record<PresetTier, EmbeddingPreset> | undefined {
  return type === undefined ? undefined : EMBEDDING_PRESETS[type];
}

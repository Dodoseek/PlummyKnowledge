import type { MessageKey } from '../../i18n/catalogs';
import type { PresetTier } from './embeddingPresets';
import type { ProviderType } from './providersApi';

/**
 * Recommended chat models: the administrator picks one by price and quality instead of looking up model ids.
 * The list ages with the providers' catalogues, so the provider page marks a recommendation the connection test
 * did not find. An OpenAI-compatible server can run any model, so it has none.
 */
export interface ChatPreset {
  modelId: string;
  displayName: string;
  /** Price, quality and size in a sentence. */
  note: MessageKey;
}

const preset = (modelId: string, displayName: string, note: MessageKey): ChatPreset => ({
  modelId,
  displayName,
  note,
});

export const CHAT_PRESETS: Partial<Record<ProviderType, Record<PresetTier, ChatPreset>>> = {
  openai: {
    economy: preset('gpt-5-nano', 'GPT-5 nano', 'chatPreset.openai.nano'),
    balanced: preset('gpt-5-mini', 'GPT-5 mini', 'chatPreset.openai.mini'),
    quality: preset('gpt-5', 'GPT-5', 'chatPreset.openai.full'),
  },
  anthropic: {
    economy: preset('claude-haiku-5-5', 'Claude Haiku', 'chatPreset.anthropic.haiku'),
    balanced: preset('claude-sonnet-5-5', 'Claude Sonnet', 'chatPreset.anthropic.sonnet'),
    quality: preset('claude-opus-5-5', 'Claude Opus', 'chatPreset.anthropic.opus'),
  },
  ollama: {
    economy: preset('qwen3:4b', 'Qwen3 4B', 'chatPreset.ollama.qwen4'),
    balanced: preset('qwen3:8b', 'Qwen3 8B', 'chatPreset.ollama.qwen8'),
    quality: preset('qwen3:14b', 'Qwen3 14B', 'chatPreset.ollama.qwen14'),
  },
};

export function chatPresetsFor(type: ProviderType | undefined): Record<PresetTier, ChatPreset> | undefined {
  return type === undefined ? undefined : CHAT_PRESETS[type];
}

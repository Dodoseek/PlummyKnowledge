/**
 * Pure translation functions (ADR-029 §1): lookup, `{name}` interpolation and plural forms chosen by
 * `Intl.PluralRules`. No React here, so they are easy to test and to use outside components.
 */

/** Plural forms by CLDR category; `other` is always required. */
export type PluralMessage = Partial<Record<Intl.LDMLPluralRule, string>> & { other: string };
export type Message = string | PluralMessage;
export type Catalog = Readonly<Record<string, Message>>;
export type Params = Readonly<Record<string, string | number>>;

const PLACEHOLDER = /\{(\w+)\}/g;

export function isPluralMessage(message: Message): message is PluralMessage {
  return typeof message === 'object';
}

/** Placeholder names of a message (all plural forms together), sorted. */
export function placeholdersOf(message: Message): string[] {
  const texts = isPluralMessage(message) ? Object.values(message) : [message];
  const names = new Set<string>();
  for (const text of texts) {
    for (const match of text.matchAll(PLACEHOLDER)) {
      if (match[1] !== undefined) names.add(match[1]);
    }
  }
  return [...names].sort();
}

/**
 * The text of a message with the parameters filled in. A plural message picks its form by `count`; `count` is
 * printed with the locale's digit grouping, other numbers as they are (ports, years, IDs).
 */
export function formatMessage(message: Message, locale: string, params: Params = {}): string {
  let text: string;
  if (isPluralMessage(message)) {
    const count = Number(params.count ?? 0);
    const category = new Intl.PluralRules(locale).select(count);
    text = message[category] ?? message.other;
  } else {
    text = message;
  }
  if (!text.includes('{')) return text;
  return text.replace(PLACEHOLDER, (whole, name: string) => {
    const value = params[name];
    if (value === undefined) return whole;
    if (name === 'count' && typeof value === 'number') return new Intl.NumberFormat(locale).format(value);
    return String(value);
  });
}

/** The likely script and region of a tag (`zh-TW` → Hant, TW; `ru` → Cyrl, RU), or undefined if it is invalid. */
function likely(tag: string): { language: string; script?: string; region?: string } | undefined {
  try {
    const locale = new Intl.Locale(tag).maximize();
    return {
      language: locale.language,
      ...(locale.script === undefined ? {} : { script: locale.script }),
      ...(locale.region === undefined ? {} : { region: locale.region }),
    };
  } catch {
    return undefined;
  }
}

/**
 * The best available locale for a list of preferences (most preferred first): an exact tag, then a tag of the
 * same language written in the same script (`ru-RU` → `ru`, `zh-TW` → `zh-Hant`, `zh-CN` → `zh-Hans`) — the one
 * of the same region first —, then any tag of that language (`pt` → `pt-BR`). Matching ignores case.
 */
export function matchLocale(
  preferences: readonly (string | null | undefined)[],
  available: readonly string[],
  fallback: string,
): string {
  const byLower = new Map(available.map((tag) => [tag.toLowerCase(), tag]));
  for (const preference of preferences) {
    if (preference === null || preference === undefined || preference === '') continue;
    const exact = byLower.get(preference.toLowerCase());
    if (exact !== undefined) return exact;
    const wanted = likely(preference);
    const language = wanted?.language ?? preference.toLowerCase().split('-')[0] ?? '';
    const candidates = available.filter((tag) => tag.toLowerCase().split('-')[0] === language);
    if (candidates.length === 0) continue;
    const sameScript = candidates.filter((tag) => likely(tag)?.script === wanted?.script);
    const sameRegion = sameScript.find((tag) => likely(tag)?.region === wanted?.region);
    const best = sameRegion ?? sameScript[0] ?? candidates.find((tag) => !tag.includes('-')) ?? candidates[0];
    if (best !== undefined) return best;
  }
  return fallback;
}

/** Scripts written right to left (Unicode, ISO 15924). */
const RTL_SCRIPTS = new Set(['Arab', 'Hebr', 'Syrc', 'Thaa', 'Nkoo', 'Adlm', 'Rohg', 'Mand', 'Samr']);

/** The text direction of a language, from its likely script (`ar`, `fa`, `he` → rtl). */
export function directionOf(tag: string): 'ltr' | 'rtl' {
  const script = likely(tag)?.script;
  return script !== undefined && RTL_SCRIPTS.has(script) ? 'rtl' : 'ltr';
}

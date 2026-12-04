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

/**
 * The best available locale for a list of preferences (most preferred first): an exact tag, then the language
 * alone (`ru-RU` → `ru`), then any tag of that language (`pt` → `pt-BR`). Matching ignores case.
 */
export function matchLocale(
  preferences: readonly (string | null | undefined)[],
  available: readonly string[],
  fallback: string,
): string {
  const byLower = new Map(available.map((tag) => [tag.toLowerCase(), tag]));
  for (const preference of preferences) {
    if (preference === null || preference === undefined || preference === '') continue;
    const wanted = preference.toLowerCase();
    const exact = byLower.get(wanted);
    if (exact !== undefined) return exact;
    const language = wanted.split('-')[0] ?? wanted;
    const base = byLower.get(language);
    if (base !== undefined) return base;
    const sameLanguage = available.find((tag) => tag.toLowerCase().split('-')[0] === language);
    if (sameLanguage !== undefined) return sameLanguage;
  }
  return fallback;
}

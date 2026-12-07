import en from './locales/en.json';
import type { Catalog } from './translate';

/**
 * Translation catalogs (ADR-029 §2): every `locales/<tag>.json` is found at build time, so a new language is a
 * new file and no code changes. English is the reference catalog and the fallback for a missing key.
 */
export type MessageKey = keyof typeof en;

export const DEFAULT_LOCALE = 'en';

const TAG = /^[a-z]{2,3}(-[A-Z]{2})?$/;

const modules = import.meta.glob<Catalog>('./locales/*.json', { eager: true, import: 'default' });

function load(): Record<string, Catalog> {
  const catalogs: Record<string, Catalog> = {};
  for (const [path, catalog] of Object.entries(modules)) {
    const tag = path.slice(path.lastIndexOf('/') + 1, -'.json'.length);
    if (TAG.test(tag)) catalogs[tag] = catalog;
  }
  return catalogs;
}

export const CATALOGS: Readonly<Record<string, Catalog>> = load();

export const REFERENCE_CATALOG: Catalog = en;

export interface LanguageOption {
  tag: string;
  /** The language's own name ("Русский"), from its catalog. */
  name: string;
}

/** The languages the switcher offers, by their own name. */
export const LANGUAGES: readonly LanguageOption[] = Object.entries(CATALOGS)
  .map(([tag, catalog]) => {
    const name = catalog['language.name'];
    return { tag, name: typeof name === 'string' ? name : tag };
  })
  .sort((a, b) => a.name.localeCompare(b.name));

export const AVAILABLE_LOCALES: readonly string[] = LANGUAGES.map((language) => language.tag);

/** Whether a language matches the search: by its own name or its tag ("ru", "pt-BR"). */
export function matchesLanguage(language: LanguageOption, query: string): boolean {
  const text = query.trim().toLocaleLowerCase();
  if (text === '') return true;
  return language.name.toLocaleLowerCase().includes(text) || language.tag.toLowerCase().startsWith(text);
}

import en from './locales/en.json';
import type { Catalog } from './translate';

/**
 * Translation catalogs (ADR-029 §2, §7): every `locales/<tag>.json` is found at build time, so a new language is a
 * new file and no code changes. English is the reference catalog, part of the bundle and the fallback for a missing
 * key; every other language is its own chunk, loaded when it is chosen.
 */
export type MessageKey = keyof typeof en;

export const DEFAULT_LOCALE = 'en';

/** BCP 47: language, optional script, optional region (`en`, `pt-BR`, `zh-Hant`), as `users.locale` allows. */
const TAG = /^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$/;

const loaders = import.meta.glob<Catalog>(['./locales/*.json', '!./locales/en.json'], { import: 'default' });

function tagOf(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1, -'.json'.length);
}

const LOADERS: ReadonlyMap<string, () => Promise<Catalog>> = new Map(
  Object.entries(loaders)
    .map(([path, load]) => [tagOf(path), load] as const)
    .filter(([tag]) => TAG.test(tag)),
);

export const REFERENCE_CATALOG: Catalog = en;

const loaded = new Map<string, Catalog>([[DEFAULT_LOCALE, REFERENCE_CATALOG]]);

/** The catalog of a language if it is already loaded (English always is). */
export function loadedCatalog(tag: string): Catalog | undefined {
  return loaded.get(tag);
}

/** Loads the catalog of a language once; an unknown language is English. */
export async function loadCatalog(tag: string): Promise<Catalog> {
  const ready = loaded.get(tag);
  if (ready !== undefined) return ready;
  const load = LOADERS.get(tag);
  if (load === undefined) return REFERENCE_CATALOG;
  const catalog = await load();
  loaded.set(tag, catalog);
  return catalog;
}

export interface LanguageOption {
  tag: string;
  /** The language's own name ("Русский", "日本語"), so that people find their language in any interface. */
  name: string;
}

/** The name of a language in itself, from the browser's CLDR data, first letter capitalized ("Español"). */
export function endonym(tag: string): string {
  try {
    const name = new Intl.DisplayNames([tag], { type: 'language' }).of(tag);
    if (name === undefined || name === tag) return tag;
    return name.charAt(0).toLocaleUpperCase(tag) + name.slice(1);
  } catch {
    return tag;
  }
}

export const AVAILABLE_LOCALES: readonly string[] = [DEFAULT_LOCALE, ...LOADERS.keys()];

/** The languages the switcher offers, by their own name. */
export const LANGUAGES: readonly LanguageOption[] = AVAILABLE_LOCALES.map((tag) => ({
  tag,
  name: endonym(tag),
})).sort((a, b) => a.name.localeCompare(b.name));

/** Whether a language matches the search: by its own name or its tag ("ru", "pt-BR"). */
export function matchesLanguage(language: LanguageOption, query: string): boolean {
  const text = query.trim().toLocaleLowerCase();
  if (text === '') return true;
  return language.name.toLocaleLowerCase().includes(text) || language.tag.toLowerCase().startsWith(text);
}

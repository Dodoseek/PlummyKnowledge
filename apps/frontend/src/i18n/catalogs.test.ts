import { describe, expect, it } from 'vitest';

import {
  AVAILABLE_LOCALES,
  DEFAULT_LOCALE,
  endonym,
  LANGUAGES,
  loadCatalog,
  loadedCatalog,
  REFERENCE_CATALOG,
} from './catalogs';
import { isPluralMessage, placeholdersOf, type Catalog, type Message } from './translate';

/**
 * Every catalog is checked against the English one (ADR-029 §2): a translation that is missing, empty, has an
 * unknown placeholder or lacks a plural form of its language fails here, not in front of a user.
 */
// All catalogs at once for the checks; the app loads them one by one.
const CATALOGS: Record<string, Catalog> = Object.fromEntries(
  Object.entries(import.meta.glob<Catalog>('./locales/*.json', { eager: true, import: 'default' })).map(
    ([path, catalog]) => [path.slice(path.lastIndexOf('/') + 1, -'.json'.length), catalog],
  ),
);
const referenceKeys = Object.keys(REFERENCE_CATALOG).sort();
const translations = Object.entries(CATALOGS).filter(([tag]) => tag !== DEFAULT_LOCALE);

function texts(message: Message): string[] {
  return isPluralMessage(message) ? Object.values(message) : [message];
}

describe('translation catalogs', () => {
  it('include the seventeen languages of the interface', () => {
    expect([...AVAILABLE_LOCALES].sort()).toEqual([
      'ar',
      'de',
      'en',
      'es',
      'fr',
      'id',
      'it',
      'ja',
      'ko',
      'nl',
      'pl',
      'pt-BR',
      'ru',
      'tr',
      'uk',
      'zh-Hans',
      'zh-Hant',
    ]);
    expect(Object.keys(CATALOGS).sort()).toEqual([...AVAILABLE_LOCALES].sort());
  });

  it('name every language in that language', () => {
    const names = Object.fromEntries(LANGUAGES.map((language) => [language.tag, language.name]));
    expect(names).toMatchObject({
      en: 'English',
      ru: 'Русский',
      es: 'Español',
      ja: '日本語',
      ar: 'العربية',
      'zh-Hans': '简体中文',
      'zh-Hant': '繁體中文',
      'pt-BR': 'Português (Brasil)',
    });
    // No two languages share a name, and every name is a real one, not a tag.
    expect(new Set(Object.values(names)).size).toBe(LANGUAGES.length);
    for (const { tag, name } of LANGUAGES) expect(name, tag).not.toBe(tag);
    expect(endonym('not a tag')).toBe('not a tag');
  });

  it('keeps English in the bundle and loads another language on demand', async () => {
    expect(loadedCatalog(DEFAULT_LOCALE)).toBe(REFERENCE_CATALOG);
    const catalog = await loadCatalog('uk');
    expect(catalog['common.save']).toBe(CATALOGS.uk?.['common.save']);
    expect(loadedCatalog('uk')).toBe(catalog);
    expect(await loadCatalog('xx')).toBe(REFERENCE_CATALOG);
  });

  it.each(translations)('%s has exactly the keys of the English catalog', (_tag, catalog) => {
    expect(Object.keys(catalog).sort()).toEqual(referenceKeys);
  });

  it.each(Object.entries(CATALOGS))('%s has no empty texts', (_tag, catalog) => {
    const empty = Object.entries(catalog)
      .filter(([, message]) => texts(message).some((text) => text.trim() === ''))
      .map(([key]) => key);
    expect(empty).toEqual([]);
  });

  // Buttons and links draw their arrows as icons: an arrow in the text would show it twice.
  it.each(Object.entries(CATALOGS))('%s has no texts that start or end with an arrow', (_tag, catalog) => {
    const arrowed = Object.entries(catalog)
      .filter(([, message]) => texts(message).some((text) => /^\s*[←→]|[←→]\s*$/u.test(text)))
      .map(([key]) => key);
    expect(arrowed).toEqual([]);
  });

  // A translation may leave a parameter out (Russian grammar sometimes needs another noun), never invent one.
  it.each(translations)('%s uses only the placeholders of the English text', (_tag, catalog) => {
    const unknown = Object.entries(catalog)
      .filter(([key, message]) => {
        const reference = REFERENCE_CATALOG[key];
        if (reference === undefined) return false;
        const allowed = new Set(placeholdersOf(reference));
        return placeholdersOf(message).some((name) => !allowed.has(name));
      })
      .map(([key]) => key);
    expect(unknown).toEqual([]);
  });

  it.each(Object.entries(CATALOGS))('%s has every plural form of its language', (tag, catalog) => {
    const categories = new Intl.PluralRules(tag).resolvedOptions().pluralCategories;
    const incomplete = Object.entries(catalog)
      .filter(([key, message]) => {
        const reference = REFERENCE_CATALOG[key];
        if (reference === undefined) return false;
        if (isPluralMessage(reference) !== isPluralMessage(message)) return true;
        return isPluralMessage(message) && categories.some((category) => message[category] === undefined);
      })
      .map(([key]) => key);
    expect(incomplete).toEqual([]);
  });

  // Direction comes from the layout (`dir`); invisible direction marks in a text would fight it.
  it.each(translations)('%s has no bidirectional control characters', (_tag, catalog) => {
    const marked = Object.entries(catalog)
      .filter(([, message]) =>
        texts(message).some((text) => /[\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(text)),
      )
      .map(([key]) => key);
    expect(marked).toEqual([]);
  });

  it('keeps markup out of the texts', () => {
    for (const catalog of Object.values(CATALOGS)) {
      for (const message of Object.values(catalog)) {
        for (const text of texts(message)) expect(text).not.toMatch(/<[a-z/]/i);
      }
    }
  });
});

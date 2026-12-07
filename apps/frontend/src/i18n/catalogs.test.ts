import { describe, expect, it } from 'vitest';

import { AVAILABLE_LOCALES, CATALOGS, DEFAULT_LOCALE, LANGUAGES, REFERENCE_CATALOG } from './catalogs';
import { isPluralMessage, placeholdersOf, type Message } from './translate';

/**
 * Every catalog is checked against the English one (ADR-029 §2): a translation that is missing, empty, has an
 * unknown placeholder or lacks a plural form of its language fails here, not in front of a user.
 */
const referenceKeys = Object.keys(REFERENCE_CATALOG).sort();
const translations = Object.entries(CATALOGS).filter(([tag]) => tag !== DEFAULT_LOCALE);

function texts(message: Message): string[] {
  return isPluralMessage(message) ? Object.values(message) : [message];
}

describe('translation catalogs', () => {
  it('include English and Russian', () => {
    expect(AVAILABLE_LOCALES).toEqual(expect.arrayContaining(['en', 'ru']));
    expect(CATALOGS[DEFAULT_LOCALE]).toBe(REFERENCE_CATALOG);
  });

  it('name every language in that language', () => {
    expect(LANGUAGES.find((language) => language.tag === 'en')?.name).toBe('English');
    expect(LANGUAGES.find((language) => language.tag === 'ru')?.name).toBe('Русский');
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

  it('keeps markup out of the texts', () => {
    for (const catalog of Object.values(CATALOGS)) {
      for (const message of Object.values(catalog)) {
        for (const text of texts(message)) expect(text).not.toMatch(/<[a-z/]/i);
      }
    }
  });
});

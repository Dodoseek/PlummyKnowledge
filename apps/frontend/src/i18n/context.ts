import { createContext, useContext } from 'react';

import { DEFAULT_LOCALE, loadedCatalog, REFERENCE_CATALOG, type MessageKey } from './catalogs';
import { directionOf, formatMessage, type Catalog, type Params } from './translate';

export interface I18n {
  /** The active language tag, e.g. `en` or `ru`. */
  locale: string;
  /** The text direction of the language: `rtl` for Arabic. */
  dir: 'ltr' | 'rtl';
  /** The text of a key; `count` picks the plural form. */
  t: (key: MessageKey, params?: Params) => string;
  /** The text of a key built at run time (an error code), or undefined when no catalog has it. */
  lookup: (key: string, params?: Params) => string | undefined;
  /** Switch the language; a signed-in user's choice is also saved on the server. */
  setLocale: (tag: string) => Promise<void>;
  formatDateTime: (value: string | number | Date) => string;
  formatDate: (value: string | number | Date) => string;
  formatNumber: (value: number, options?: Intl.NumberFormatOptions) => string;
}

export type Translate = I18n['t'];
export type Lookup = I18n['lookup'];

/** The translation functions of a language; without its catalog (not loaded yet, unknown) the texts are English. */
export function createI18n(
  locale: string,
  setLocale: I18n['setLocale'],
  catalog: Catalog = loadedCatalog(locale) ?? REFERENCE_CATALOG,
): I18n {
  const lookup = (key: string, params?: Params) => {
    const message = catalog[key] ?? REFERENCE_CATALOG[key];
    return message === undefined ? undefined : formatMessage(message, locale, params);
  };
  const dateTime = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' });
  const date = new Intl.DateTimeFormat(locale, { dateStyle: 'medium' });
  return {
    locale,
    dir: directionOf(locale),
    t: (key, params) => lookup(key, params) ?? key,
    lookup,
    setLocale,
    formatDateTime: (value) => dateTime.format(new Date(value)),
    formatDate: (value) => date.format(new Date(value)),
    formatNumber: (value, options) => new Intl.NumberFormat(locale, options).format(value),
  };
}

/** English without a provider (isolated component tests); the app always renders inside I18nProvider. */
const FALLBACK = createI18n(DEFAULT_LOCALE, () => Promise.resolve());

export const I18nContext = createContext<I18n>(FALLBACK);

export function useI18n(): I18n {
  return useContext(I18nContext);
}

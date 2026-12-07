import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { authApi, useUpdateMyProfileMutation } from '../features/auth/authApi';
import { AVAILABLE_LOCALES, DEFAULT_LOCALE, loadCatalog, loadedCatalog, REFERENCE_CATALOG } from './catalogs';
import { createI18n, I18nContext } from './context';
import { browserLanguages, readStoredLocale, writeStoredLocale } from './storage';
import { matchLocale } from './translate';

/**
 * The active language (ADR-029 §3): the signed-in user's choice on the server, then the choice in this browser,
 * then the browser's languages (`Accept-Language`), then English. Reads the cached session only.
 */
export function I18nProvider({ children }: { children: ReactNode }) {
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const [updateProfile] = useUpdateMyProfileMutation();
  const [stored, setStored] = useState(readStoredLocale);
  const serverLocale = session?.user.locale ?? null;
  const signedIn = session !== undefined;

  const wanted = matchLocale(
    [serverLocale, stored, ...browserLanguages()],
    AVAILABLE_LOCALES,
    DEFAULT_LOCALE,
  );
  // The language on screen: the wanted one once its catalog is loaded, the previous one meanwhile.
  const [shown, setShown] = useState(() => (loadedCatalog(wanted) === undefined ? null : wanted));
  const locale = loadedCatalog(wanted) === undefined ? shown : wanted;

  useEffect(() => {
    let current = true;
    loadCatalog(wanted)
      .then(() => {
        if (current) setShown(wanted);
      })
      .catch(() => {
        // The chunk could not be loaded (network, a new deployment): English until the next try.
        if (current) setShown((previous) => previous ?? DEFAULT_LOCALE);
      });
    return () => {
      current = false;
    };
  }, [wanted]);

  const setLocale = useCallback(
    async (tag: string) => {
      writeStoredLocale(tag);
      setStored(tag);
      if (signedIn) {
        await updateProfile({ locale: tag }).unwrap();
      }
    },
    [signedIn, updateProfile],
  );

  const value = useMemo(
    () => createI18n(locale ?? DEFAULT_LOCALE, setLocale, loadedCatalog(locale ?? '') ?? REFERENCE_CATALOG),
    [locale, setLocale],
  );

  // The whole page follows the language: `lang` picks fonts and hyphenation, `dir` mirrors the layout (Arabic).
  useEffect(() => {
    if (locale === null) return;
    document.documentElement.lang = locale;
    document.documentElement.dir = value.dir;
  }, [locale, value.dir]);

  // The first language is loading: nothing yet rather than a flash of English (one small request).
  if (locale === null) return null;

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

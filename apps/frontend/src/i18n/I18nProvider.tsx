import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { authApi, useUpdateMyProfileMutation } from '../features/auth/authApi';
import { AVAILABLE_LOCALES, DEFAULT_LOCALE } from './catalogs';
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

  const locale = matchLocale(
    [serverLocale, stored, ...browserLanguages()],
    AVAILABLE_LOCALES,
    DEFAULT_LOCALE,
  );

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

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  const value = useMemo(() => createI18n(locale, setLocale), [locale, setLocale]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

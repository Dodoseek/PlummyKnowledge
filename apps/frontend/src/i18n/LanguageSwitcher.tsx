import { MenuItemOption, MenuOptionGroup, Select, useToast, type SelectProps } from '@chakra-ui/react';

import { LANGUAGES } from './catalogs';
import { useI18n } from './context';

/** Switches the language and reports a failure to save it on the server (the previous one comes back). */
function useSwitchLanguage(): (tag: string) => void {
  const { setLocale, t } = useI18n();
  const toast = useToast();
  return (tag: string) => {
    setLocale(tag).catch(() => {
      toast({ status: 'error', title: t('language.saveFailed') });
    });
  };
}

/** A language list: on the pages before sign-in and on My account (ADR-029 §3). */
export function LanguageSelect(props: Omit<SelectProps, 'value' | 'onChange'>) {
  const { locale, t } = useI18n();
  const switchLanguage = useSwitchLanguage();
  return (
    <Select
      aria-label={t('language.label')}
      value={locale}
      onChange={(event) => {
        switchLanguage(event.target.value);
      }}
      {...props}
    >
      {LANGUAGES.map((language) => (
        <option key={language.tag} value={language.tag} lang={language.tag}>
          {language.name}
        </option>
      ))}
    </Select>
  );
}

/** The languages as choices inside the account menu. */
export function LanguageMenuGroup() {
  const { locale, t } = useI18n();
  const switchLanguage = useSwitchLanguage();
  return (
    <MenuOptionGroup
      title={t('language.label')}
      type="radio"
      value={locale}
      onChange={(value) => {
        if (typeof value === 'string' && value !== locale) switchLanguage(value);
      }}
    >
      {LANGUAGES.map((language) => (
        <MenuItemOption key={language.tag} value={language.tag} lang={language.tag}>
          {language.name}
        </MenuItemOption>
      ))}
    </MenuOptionGroup>
  );
}

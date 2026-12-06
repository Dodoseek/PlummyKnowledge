import { MenuItemOption, MenuOptionGroup, useToast } from '@chakra-ui/react';

import { LanguageIcon } from '../shared/components/icons';
import { MenuDisclosure } from '../shared/components/MenuDisclosure';
import { Select, type SelectProps } from '../shared/components/Select';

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
export function LanguageSelect(props: Omit<SelectProps, 'options' | 'value' | 'onChange'>) {
  const { locale, t } = useI18n();
  const switchLanguage = useSwitchLanguage();
  return (
    <Select
      aria-label={t('language.label')}
      leftIcon={<LanguageIcon boxSize={4} />}
      value={locale}
      onChange={switchLanguage}
      options={LANGUAGES.map((language) => ({
        value: language.tag,
        label: language.name,
        lang: language.tag,
      }))}
      {...props}
    />
  );
}

/**
 * The language in the account menu: a row with the current language that unfolds the list. The list comes from
 * the catalogs (`LANGUAGES`), so a new `locales/<tag>.json` appears here without changes; each language is
 * named in itself.
 */
export function LanguageMenuSection({ isOpen, onToggle }: { isOpen: boolean; onToggle: () => void }) {
  const { locale, t } = useI18n();
  const switchLanguage = useSwitchLanguage();
  const current = LANGUAGES.find((language) => language.tag === locale);
  return (
    <MenuDisclosure
      icon={<LanguageIcon boxSize={4} />}
      label={t('language.label')}
      value={current?.name ?? locale}
      valueLang={locale}
      isOpen={isOpen}
      onToggle={onToggle}
    >
      <MenuOptionGroup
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
    </MenuDisclosure>
  );
}

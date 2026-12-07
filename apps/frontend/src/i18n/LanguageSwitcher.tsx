import {
  Button,
  Flex,
  Input,
  MenuItem,
  Modal,
  ModalBody,
  ModalCloseButton,
  ModalContent,
  ModalHeader,
  ModalOverlay,
  Stack,
  Text,
  useToast,
} from '@chakra-ui/react';
import { useRef, useState } from 'react';

import { CheckIcon, ChevronRightIcon, LanguageIcon } from '../shared/components/icons';
import { Select, type SelectProps } from '../shared/components/Select';

import { LANGUAGES, matchesLanguage } from './catalogs';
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
 * The language row of the account menu: the current language, named in itself. It opens {@link LanguageDialog}
 * (the menu closes), so the menu itself never grows or moves.
 */
export function LanguageMenuItem({ onOpen }: { onOpen: () => void }) {
  const { locale, t } = useI18n();
  const current = LANGUAGES.find((language) => language.tag === locale);
  return (
    <MenuItem icon={<LanguageIcon boxSize={4} />} aria-haspopup="dialog" onClick={onOpen}>
      <Flex align="center" gap={2} minW={0}>
        <Text as="span" flex="1" noOfLines={1}>
          {t('language.label')}
        </Text>
        <Text as="span" fontSize="sm" color="fg.subtle" noOfLines={1} maxW="8rem" lang={locale}>
          {current?.name ?? locale}
        </Text>
        <ChevronRightIcon aria-hidden boxSize={4} color="fg.subtle" />
      </Flex>
    </MenuItem>
  );
}

/**
 * The language chooser opened from the account menu: a search field and the languages of the catalogs (a new
 * `locales/<tag>.json` appears here without changes), each named in itself, the current one checked.
 */
export function LanguageDialog({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const { locale, t } = useI18n();
  const switchLanguage = useSwitchLanguage();
  const [query, setQuery] = useState('');
  const search = useRef<HTMLInputElement>(null);
  const shown = LANGUAGES.filter((language) => matchesLanguage(language, query));
  const close = () => {
    setQuery('');
    onClose();
  };
  return (
    <Modal isOpen={isOpen} onClose={close} initialFocusRef={search} size="sm" scrollBehavior="inside">
      <ModalOverlay />
      <ModalContent>
        <ModalHeader>{t('language.dialogTitle')}</ModalHeader>
        <ModalCloseButton />
        <ModalBody pb={6}>
          <Input
            ref={search}
            type="search"
            aria-label={t('language.search')}
            placeholder={t('language.search')}
            value={query}
            mb={3}
            onChange={(event) => {
              setQuery(event.target.value);
            }}
          />
          {shown.length === 0 ? (
            <Text color="fg.subtle" fontSize="sm" px={1} data-testid="language-no-match">
              {t('language.noMatch')}
            </Text>
          ) : (
            <Stack role="radiogroup" aria-label={t('language.label')} spacing={1}>
              {shown.map((language) => {
                const checked = language.tag === locale;
                return (
                  <Button
                    key={language.tag}
                    role="radio"
                    aria-checked={checked}
                    lang={language.tag}
                    variant="ghost"
                    justifyContent="space-between"
                    fontWeight={checked ? 700 : 400}
                    color={checked ? 'fg.accent' : 'fg.default'}
                    bg={checked ? 'bg.active' : 'transparent'}
                    {...(checked ? { rightIcon: <CheckIcon boxSize={4} /> } : {})}
                    onClick={() => {
                      if (!checked) switchLanguage(language.tag);
                      close();
                    }}
                  >
                    {language.name}
                  </Button>
                );
              })}
            </Stack>
          )}
        </ModalBody>
      </ModalContent>
    </Modal>
  );
}

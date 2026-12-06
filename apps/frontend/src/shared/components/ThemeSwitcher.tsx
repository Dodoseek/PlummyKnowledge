import {
  Button,
  Flex,
  HStack,
  IconButton,
  MenuItemOption,
  MenuOptionGroup,
  SimpleGrid,
  Tooltip,
  type StackProps,
} from '@chakra-ui/react';
import type { ReactElement } from 'react';

import { THEME_PREFERENCES, useThemePreference, type ThemePreference } from '../../app/themePreference';
import { useI18n } from '../../i18n/context';
import { DarkModeIcon, LightModeIcon, SystemModeIcon } from './icons';
import { MenuDisclosure } from './MenuDisclosure';

const ICONS: Record<ThemePreference, ReactElement> = {
  light: <LightModeIcon boxSize={4} />,
  dark: <DarkModeIcon boxSize={4} />,
  system: <SystemModeIcon boxSize={4} />,
};

/** A compact segmented control (light, dark, system): on the pages before sign-in, next to the language. */
export function ThemeSegmented(props: StackProps) {
  const { t } = useI18n();
  const [preference, setPreference] = useThemePreference();
  return (
    <HStack
      role="radiogroup"
      aria-label={t('theme.label')}
      spacing={0.5}
      p={0.5}
      borderRadius="xl"
      borderWidth="1px"
      borderColor="border.strong"
      bg="bg.surface"
      {...props}
    >
      {THEME_PREFERENCES.map((value) => {
        const label = t(`theme.${value}`);
        const checked = value === preference;
        return (
          <Tooltip key={value} label={label} openDelay={300}>
            <IconButton
              role="radio"
              aria-checked={checked}
              aria-label={label}
              icon={ICONS[value]}
              size="sm"
              variant="ghost"
              minW={9}
              borderRadius="lg"
              bg={checked ? 'bg.active' : 'transparent'}
              color={checked ? 'fg.accent' : 'fg.muted'}
              onClick={() => {
                setPreference(value);
              }}
            />
          </Tooltip>
        );
      })}
    </HStack>
  );
}

/** The theme in the account menu: a row with the current theme that unfolds the three choices with icons. */
export function ThemeMenuSection({ isOpen, onToggle }: { isOpen: boolean; onToggle: () => void }) {
  const { t } = useI18n();
  const [preference, setPreference] = useThemePreference();
  return (
    <MenuDisclosure
      icon={ICONS[preference]}
      label={t('theme.label')}
      value={t(`theme.${preference}`)}
      isOpen={isOpen}
      onToggle={onToggle}
    >
      <MenuOptionGroup
        type="radio"
        value={preference}
        onChange={(value) => {
          if (value === 'light' || value === 'dark' || value === 'system') setPreference(value);
        }}
      >
        {THEME_PREFERENCES.map((value) => (
          <MenuItemOption key={value} value={value}>
            <HStack as="span" spacing={2}>
              <Flex as="span" aria-hidden color="fg.muted">
                {ICONS[value]}
              </Flex>
              <span>{t(`theme.${value}`)}</span>
            </HStack>
          </MenuItemOption>
        ))}
      </MenuOptionGroup>
    </MenuDisclosure>
  );
}

/** Three large choices with icons, on the account page (Appearance). */
export function ThemeTiles() {
  const { t } = useI18n();
  const [preference, setPreference] = useThemePreference();
  return (
    <SimpleGrid role="radiogroup" aria-label={t('theme.label')} columns={3} spacing={3} maxW="md">
      {THEME_PREFERENCES.map((value) => {
        const checked = value === preference;
        return (
          <Button
            key={value}
            role="radio"
            aria-checked={checked}
            variant="unstyled"
            display="flex"
            flexDirection="column"
            alignItems="center"
            gap={1.5}
            h="auto"
            minH="72px"
            p={3}
            borderRadius="xl"
            borderWidth={checked ? '2px' : '1px'}
            borderColor={checked ? 'brand.500' : 'border.strong'}
            bg={checked ? 'bg.active' : 'transparent'}
            color={checked ? 'fg.accent' : 'fg.default'}
            fontSize="sm"
            fontWeight={700}
            _hover={{ bg: checked ? 'bg.active' : 'bg.hover' }}
            onClick={() => {
              setPreference(value);
            }}
          >
            {ICONS[value]}
            {t(`theme.${value}`)}
          </Button>
        );
      })}
    </SimpleGrid>
  );
}

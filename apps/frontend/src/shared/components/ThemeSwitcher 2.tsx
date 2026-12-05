import {
  HStack,
  IconButton,
  MenuItemOption,
  MenuOptionGroup,
  Tooltip,
  type StackProps,
} from '@chakra-ui/react';
import type { ReactElement } from 'react';

import { THEME_PREFERENCES, useThemePreference, type ThemePreference } from '../../app/themePreference';
import { useI18n } from '../../i18n/context';
import { DarkModeIcon, LightModeIcon, SystemModeIcon } from './icons';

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

/** The themes as choices inside the account menu. */
export function ThemeMenuGroup() {
  const { t } = useI18n();
  const [preference, setPreference] = useThemePreference();
  return (
    <MenuOptionGroup
      title={t('theme.label')}
      type="radio"
      value={preference}
      onChange={(value) => {
        if (value === 'light' || value === 'dark' || value === 'system') setPreference(value);
      }}
    >
      {THEME_PREFERENCES.map((value) => (
        <MenuItemOption key={value} value={value}>
          {t(`theme.${value}`)}
        </MenuItemOption>
      ))}
    </MenuOptionGroup>
  );
}

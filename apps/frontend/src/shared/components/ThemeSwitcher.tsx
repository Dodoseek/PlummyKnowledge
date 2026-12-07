import {
  Button,
  Flex,
  HStack,
  IconButton,
  MenuItemOption,
  SimpleGrid,
  Text,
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

/**
 * The theme row of the account menu: three icon choices in one line (light, dark, system). They are menu items
 * (`menuitemradio`), so the arrows reach them like any other item; choosing one keeps the menu open and nothing
 * in it moves.
 */
export function ThemeMenuRow() {
  const { t } = useI18n();
  const [preference, setPreference] = useThemePreference();
  return (
    <Flex role="group" aria-label={t('theme.label')} align="center" gap={2} px={3} py={1}>
      <Text as="span" flex="1" fontSize="sm" aria-hidden>
        {t('theme.label')}
      </Text>
      <HStack spacing={0.5} p={0.5} borderRadius="lg" borderWidth="1px" borderColor="border.strong">
        {THEME_PREFERENCES.map((value) => {
          const checked = value === preference;
          const label = t(`theme.${value}`);
          return (
            <MenuItemOption
              key={value}
              type="radio"
              value={value}
              isChecked={checked}
              closeOnSelect={false}
              aria-label={label}
              title={label}
              icon={null}
              iconSpacing={0}
              w={9}
              minW={9}
              minH={8}
              h={8}
              p={0}
              justifyContent="center"
              borderRadius="md"
              bg={checked ? 'bg.active' : 'transparent'}
              color={checked ? 'fg.accent' : 'fg.muted'}
              _hover={{ bg: checked ? 'bg.active' : 'bg.hover' }}
              _focus={{ bg: checked ? 'bg.active' : 'bg.hover', boxShadow: 'outline' }}
              onClick={() => {
                setPreference(value);
              }}
            >
              <Flex as="span" aria-hidden justify="center">
                {ICONS[value]}
              </Flex>
            </MenuItemOption>
          );
        })}
      </HStack>
    </Flex>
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

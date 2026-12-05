import { Box, Flex, Text } from '@chakra-ui/react';
import { Outlet } from 'react-router';

import { LanguageSelect } from '../i18n/LanguageSwitcher';
import { config } from '../shared/config/env';
import { Logo } from '../shared/components/Logo';
import { ThemeSegmented } from '../shared/components/ThemeSwitcher';

/** Pages without a session (sign-in, activation, setup, not found): a calm centered column, no navigation. */
export function AuthLayout() {
  return (
    <Flex direction="column" minH="100dvh" bg="bg.sidebar" px={4}>
      <Flex justify="flex-end" align="center" pt={3} gap={2} wrap="wrap">
        <LanguageSelect size="sm" w="auto" />
        <ThemeSegmented />
      </Flex>
      <Flex justify="center" pt={{ base: 4, md: 10 }} pb={8}>
        <Logo />
      </Flex>
      <Box as="main" flex="1" w="full" maxW="lg" mx="auto" pb={12}>
        <Outlet />
      </Box>
      <Text textAlign="center" fontSize="xs" color="fg.subtle" pb={4} data-testid="app-version">
        v{config.appVersion}
      </Text>
    </Flex>
  );
}

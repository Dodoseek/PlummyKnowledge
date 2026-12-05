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
      <Flex
        justify="flex-end"
        align="center"
        pt={{ base: 3, md: 6 }}
        gap={2}
        wrap="wrap"
        w="full"
        maxW="5xl"
        mx="auto"
      >
        <LanguageSelect size="sm" w="auto" />
        <ThemeSegmented />
      </Flex>
      <Flex direction="column" flex="1" justify="center" pt={{ base: 6, md: 10 }} pb={12}>
        <Flex justify="center" pb={6}>
          <Logo size="lg" />
        </Flex>
        <Box as="main" w="full" maxW="2xl" mx="auto">
          <Outlet />
        </Box>
      </Flex>
      <Text textAlign="center" fontSize="xs" color="fg.subtle" pb={4} data-testid="app-version">
        v{config.appVersion}
      </Text>
    </Flex>
  );
}

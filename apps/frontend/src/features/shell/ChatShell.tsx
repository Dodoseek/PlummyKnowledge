import {
  Box,
  Drawer,
  DrawerContent,
  DrawerOverlay,
  Flex,
  HStack,
  IconButton,
  useBreakpointValue,
  useDisclosure,
} from '@chakra-ui/react';
import { useState } from 'react';
import { Link as RouterLink, Outlet } from 'react-router';

import { useI18n } from '../../i18n/context';
import { EditIcon, MenuIcon } from '../../shared/components/icons';
import { Logo } from '../../shared/components/Logo';
import { NotificationBell } from '../notifications/NotificationBell';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { readSidebarCollapsed, writeSidebarCollapsed } from './sidebarPreference';
import { Sidebar } from './Sidebar';

/**
 * The signed-in application: a sidebar with the chats and the account menu, and the page on the right. On a
 * narrow screen the sidebar slides in over the page.
 */
export function ChatShell() {
  const { t } = useI18n();
  // Read on the first render (no server rendering here): a phone never gets a frame of the desktop layout, in
  // which the page beside the sidebar is a few pixels wide.
  const narrow = useBreakpointValue({ base: true, md: false }, { ssr: false }) ?? false;
  const [collapsed, setCollapsed] = useState(readSidebarCollapsed);
  const drawer = useDisclosure();
  const canChat = useHasPermission(PERMISSIONS.chatUse);

  const toggle = () => {
    setCollapsed((current) => {
      writeSidebarCollapsed(!current);
      return !current;
    });
  };

  return (
    <Flex h="100dvh" overflow="hidden">
      {!narrow && (
        <Box
          as="aside"
          aria-label={t('shell.sidebar')}
          w={collapsed ? '64px' : '260px'}
          flexShrink={0}
          bg="bg.sidebar"
          borderEndWidth="1px"
          borderColor="border.subtle"
          transition="width 240ms cubic-bezier(0.2, 0, 0, 1)"
        >
          <Sidebar collapsed={collapsed} onToggle={toggle} onNavigate={() => undefined} />
        </Box>
      )}
      {narrow && (
        <Drawer isOpen={drawer.isOpen} onClose={drawer.onClose} placement="start">
          <DrawerOverlay />
          <DrawerContent maxW="300px" bg="bg.sidebar" aria-label={t('shell.sidebar')}>
            <Sidebar collapsed={false} drawer onToggle={drawer.onClose} onNavigate={drawer.onClose} />
          </DrawerContent>
        </Drawer>
      )}
      <Flex direction="column" flex="1" minW={0} h="full">
        {narrow && (
          <Flex
            as="header"
            align="center"
            justify="space-between"
            gap={2}
            px={2}
            py={1}
            bg="bg.sidebar"
            borderBottomWidth="1px"
            borderColor="border.subtle"
            flexShrink={0}
          >
            <IconButton
              aria-label={t('shell.openMenu')}
              icon={<MenuIcon />}
              variant="ghost"
              boxSize="44px"
              onClick={drawer.onOpen}
            />
            <Logo />
            <HStack spacing={0}>
              <NotificationBell />
              {canChat ? (
                <IconButton
                  as={RouterLink}
                  to="/chat"
                  aria-label={t('shell.newChat')}
                  icon={<EditIcon />}
                  variant="ghost"
                  boxSize="44px"
                  color="fg.accent"
                />
              ) : (
                <Box w="44px" flexShrink={0} />
              )}
            </HStack>
          </Flex>
        )}
        <Box as="main" flex="1" minH={0} display="flex" flexDirection="column">
          <Outlet />
        </Box>
      </Flex>
    </Flex>
  );
}

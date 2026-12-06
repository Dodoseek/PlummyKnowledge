import { Box, Button, Flex, IconButton, Stack, Tooltip } from '@chakra-ui/react';
import { Link as RouterLink, useParams } from 'react-router';

import { useI18n } from '../../i18n/context';
import { AddIcon, CloseIcon, SidebarIcon } from '../../shared/components/icons';
import { Logo } from '../../shared/components/Logo';
import { UserMenu } from '../auth/UserMenu';
import { NotificationBell } from '../notifications/NotificationBell';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { ConversationList } from './ConversationList';

interface SidebarProps {
  /** Desktop only: the narrow rail with icons. */
  collapsed: boolean;
  /** Collapses or expands the desktop sidebar; on a phone, closes the drawer. */
  onToggle: () => void;
  /** Called after following a link (closes the drawer on a phone). */
  onNavigate: () => void;
  /** In the drawer on a narrow screen. */
  drawer?: boolean;
}

/** New chat, the user's chats and the account menu. Chats are shown only with `chat.use`. */
export function Sidebar({ collapsed, onToggle, onNavigate, drawer = false }: SidebarProps) {
  const { t } = useI18n();
  const { conversationId } = useParams();
  const canChat = useHasPermission(PERMISSIONS.chatUse);

  if (collapsed) {
    return (
      <Flex direction="column" align="center" h="full" py={3} gap={3}>
        <Tooltip label={t('shell.expandSidebar')} placement="right">
          <IconButton
            aria-label={t('shell.expandSidebar')}
            icon={<SidebarIcon />}
            variant="ghost"
            onClick={onToggle}
          />
        </Tooltip>
        {canChat && (
          <Tooltip label={t('shell.newChat')} placement="right">
            <IconButton
              as={RouterLink}
              to="/chat"
              aria-label={t('shell.newChat')}
              icon={<AddIcon />}
              variant="primary"
              borderRadius="full"
            />
          </Tooltip>
        )}
        <Box flex="1" />
        <NotificationBell />
        <UserMenu compact />
      </Flex>
    );
  }

  return (
    <Flex direction="column" h="full" minW={0}>
      <Flex align="center" justify="space-between" px={drawer ? 4 : 3} pt={3} pb={3} gap={2}>
        <Logo />
        <IconButton
          aria-label={drawer ? t('shell.closeMenu') : t('shell.collapseSidebar')}
          icon={drawer ? <CloseIcon /> : <SidebarIcon />}
          variant="ghost"
          size="sm"
          color="fg.muted"
          onClick={onToggle}
        />
      </Flex>
      {canChat && (
        <Box px={drawer ? 4 : 3} pb={4}>
          <Button
            as={RouterLink}
            to="/chat"
            onClick={onNavigate}
            leftIcon={<AddIcon />}
            variant="primary"
            w="full"
          >
            {t('shell.newChat')}
          </Button>
        </Box>
      )}
      <Stack flex="1" overflowY="auto" px={2} pb={4} minH={0}>
        {canChat && <ConversationList activeId={conversationId} onNavigate={onNavigate} />}
      </Stack>
      <Flex
        px={drawer ? 3 : 2}
        py={3}
        gap={1}
        align="center"
        borderTopWidth="1px"
        borderColor="border.subtle"
      >
        <Box flex="1" minW={0}>
          <UserMenu onNavigate={onNavigate} />
        </Box>
        {/* On a phone the bell is in the top bar, outside the drawer. */}
        {!drawer && <NotificationBell />}
      </Flex>
    </Flex>
  );
}

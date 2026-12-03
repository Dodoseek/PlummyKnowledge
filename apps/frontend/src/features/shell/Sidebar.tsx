import { Box, Button, Flex, IconButton, Stack, Tooltip } from '@chakra-ui/react';
import { Link as RouterLink, useParams } from 'react-router';

import { AddIcon, CloseIcon, SidebarIcon } from '../../shared/components/icons';
import { Logo } from '../../shared/components/Logo';
import { UserMenu } from '../auth/UserMenu';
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
  const { conversationId } = useParams();
  const canChat = useHasPermission(PERMISSIONS.chatUse);

  if (collapsed) {
    return (
      <Flex direction="column" align="center" h="full" py={3} gap={3}>
        <Tooltip label="Expand sidebar" placement="right">
          <IconButton aria-label="Expand sidebar" icon={<SidebarIcon />} variant="ghost" onClick={onToggle} />
        </Tooltip>
        {canChat && (
          <Tooltip label="New chat" placement="right">
            <IconButton
              as={RouterLink}
              to="/chat"
              aria-label="New chat"
              icon={<AddIcon />}
              variant="primary"
              borderRadius="full"
            />
          </Tooltip>
        )}
        <Box flex="1" />
        <UserMenu compact />
      </Flex>
    );
  }

  return (
    <Flex direction="column" h="full" minW={0}>
      <Flex align="center" justify="space-between" pl={4} pr={2} pt={4} pb={3} gap={1}>
        <Logo />
        <IconButton
          aria-label={drawer ? 'Close menu' : 'Collapse sidebar'}
          icon={drawer ? <CloseIcon /> : <SidebarIcon />}
          variant="ghost"
          size="sm"
          onClick={onToggle}
        />
      </Flex>
      {canChat && (
        <Box px={3} pb={4}>
          <Button
            as={RouterLink}
            to="/chat"
            onClick={onNavigate}
            leftIcon={<AddIcon />}
            variant="primary"
            w="full"
            justifyContent="flex-start"
          >
            New chat
          </Button>
        </Box>
      )}
      <Stack flex="1" overflowY="auto" px={2} pb={4} minH={0}>
        {canChat && <ConversationList activeId={conversationId} onNavigate={onNavigate} />}
      </Stack>
      <Box px={2} py={3} borderTopWidth="1px" borderColor="border.subtle">
        <UserMenu onNavigate={onNavigate} />
      </Box>
    </Flex>
  );
}

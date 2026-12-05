import { Box, Container, Link } from '@chakra-ui/react';
import { Link as RouterLink, Outlet, useLocation } from 'react-router';

import { useI18n } from '../../i18n/context';
import { ArrowBackIcon } from '../../shared/components/icons';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { CHAT_TARGET, parentOf } from './backTarget';

/**
 * Pages opened from the account menu (account, documents, administration): scrollable, with a way one level up
 * (an item to its list, an administration section to the administration, the rest to the chat).
 */
export function SecondaryLayout() {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const canChat = useHasPermission(PERMISSIONS.chatUse);
  const back = parentOf(pathname) ?? (canChat ? CHAT_TARGET : null);
  return (
    <Box flex="1" overflowY="auto">
      <Container maxW="container.lg" py={{ base: 4, md: 8 }} px={{ base: 4, md: 8 }}>
        {back !== null && (
          <Link
            as={RouterLink}
            to={back.to}
            display="inline-flex"
            alignItems="center"
            gap={2}
            fontSize="sm"
            color="fg.accent"
            mb={6}
            data-testid="back-link"
          >
            <ArrowBackIcon boxSize={4} />
            {t(back.label)}
          </Link>
        )}
        <Outlet />
      </Container>
    </Box>
  );
}

import { Box, Container, Link } from '@chakra-ui/react';
import { Link as RouterLink, Outlet } from 'react-router';

import { useI18n } from '../../i18n/context';
import { ArrowBackIcon } from '../../shared/components/icons';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';

/** Pages opened from the account menu (account, documents, administration): scrollable, with a way back. */
export function SecondaryLayout() {
  const { t } = useI18n();
  const canChat = useHasPermission(PERMISSIONS.chatUse);
  return (
    <Box flex="1" overflowY="auto">
      <Container maxW="container.lg" py={{ base: 4, md: 8 }} px={{ base: 4, md: 8 }}>
        {canChat && (
          <Link
            as={RouterLink}
            to="/chat"
            display="inline-flex"
            alignItems="center"
            gap={2}
            fontSize="sm"
            color="fg.muted"
            mb={6}
          >
            <ArrowBackIcon boxSize={4} />
            {t('shell.backToChat')}
          </Link>
        )}
        <Outlet />
      </Container>
    </Box>
  );
}

import {
  Drawer,
  DrawerBody,
  DrawerCloseButton,
  DrawerContent,
  DrawerFooter,
  DrawerHeader,
  DrawerOverlay,
  Link,
  useBreakpointValue,
} from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { OpenInNewIcon } from '../../shared/components/icons';
import { viewerPath, type SourceAddress } from '../chat/chatApi';
import { SourceContent } from './SourceViewerPage';

/** The cited passage next to the chat (full screen on a phone). The backend checks access on every open. */
export function SourcePanel({ address, onClose }: { address: SourceAddress | null; onClose: () => void }) {
  const { t } = useI18n();
  const size = useBreakpointValue({ base: 'full', md: 'md' }, { fallback: 'md' }) ?? 'md';
  const path =
    address === null
      ? null
      : viewerPath({
          document_id: address.documentId,
          document_version_id: address.versionId,
          chunk_id: address.chunkId,
        });
  return (
    <Drawer isOpen={address !== null} onClose={onClose} placement="end" size={size}>
      <DrawerOverlay bg="blackAlpha.300" />
      <DrawerContent bg="bg.surface" data-testid="source-panel">
        <DrawerCloseButton aria-label={t('viewer.close')} top={4} insetEnd={4} color="fg.muted" />
        <DrawerHeader
          as="h2"
          fontFamily="heading"
          fontWeight={600}
          fontSize="20px"
          borderBottomWidth="1px"
          borderColor="border.subtle"
          mx={5}
          px={0}
          pt={5}
          pb={3}
        >
          {t('viewer.source')}
        </DrawerHeader>
        <DrawerBody px={5} py={4}>
          {address !== null && <SourceContent {...address} />}
        </DrawerBody>
        {path !== null && (
          <DrawerFooter
            justifyContent="flex-start"
            borderTopWidth="1px"
            borderColor="border.subtle"
            mx={5}
            px={0}
            py={3}
          >
            <Link
              as={RouterLink}
              to={path}
              display="inline-flex"
              alignItems="center"
              gap={1.5}
              fontWeight={700}
              color="fg.accent"
              onClick={onClose}
            >
              {t('viewer.openSeparately')}
              <OpenInNewIcon boxSize={4} aria-hidden />
            </Link>
          </DrawerFooter>
        )}
      </DrawerContent>
    </Drawer>
  );
}

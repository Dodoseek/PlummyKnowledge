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
    <Drawer isOpen={address !== null} onClose={onClose} placement="right" size={size}>
      <DrawerOverlay bg="blackAlpha.300" />
      <DrawerContent bg="bg.surface" data-testid="source-panel">
        <DrawerCloseButton aria-label={t('viewer.close')} />
        <DrawerHeader fontSize="sm" color="fg.subtle" fontWeight={700}>
          {t('viewer.source')}
        </DrawerHeader>
        <DrawerBody>{address !== null && <SourceContent {...address} />}</DrawerBody>
        {path !== null && (
          <DrawerFooter justifyContent="flex-start">
            <Link as={RouterLink} to={path} fontSize="sm" color="fg.accent" onClick={onClose}>
              {t('viewer.openSeparately')}
            </Link>
          </DrawerFooter>
        )}
      </DrawerContent>
    </Drawer>
  );
}

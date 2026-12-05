import { Badge, HStack, Text } from '@chakra-ui/react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import type { AccessLevel, DocumentStatus, KnowledgeBase } from './knowledgeApi';

const STATUS: Record<DocumentStatus, { label: MessageKey; color: string }> = {
  pending: { label: 'docStatus.pending', color: 'gray' },
  processing: { label: 'docStatus.processing', color: 'blue' },
  indexed: { label: 'docStatus.indexed', color: 'green' },
  failed: { label: 'docStatus.failed', color: 'red' },
  skipped: { label: 'docStatus.skipped', color: 'yellow' },
};

export function DocumentStatusBadge({ status }: { status: DocumentStatus }) {
  const { t } = useI18n();
  const { label, color } = STATUS[status];
  return <Badge colorScheme={color}>{t(label)}</Badge>;
}

export function AccessBadge({ level }: { level: AccessLevel }) {
  const { t } = useI18n();
  return (
    <Badge colorScheme={level === 'manage' ? 'purple' : 'gray'}>
      {level === 'manage' ? t('access.manage') : t('access.read')}
    </Badge>
  );
}

export function IndexingSummary({ indexing }: { indexing: KnowledgeBase['indexing'] }) {
  const { t } = useI18n();
  return (
    <HStack spacing={3} fontSize="sm">
      <Text>{t('indexing.total', { count: indexing.documents_total })}</Text>
      <Text color="status.success">{t('indexing.indexed', { count: indexing.indexed })}</Text>
      {indexing.processing > 0 && (
        <Text color="status.info">{t('indexing.processing', { count: indexing.processing })}</Text>
      )}
      {indexing.failed > 0 && (
        <Text color="status.danger">{t('indexing.failed', { count: indexing.failed })}</Text>
      )}
    </HStack>
  );
}

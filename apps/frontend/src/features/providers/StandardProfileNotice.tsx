import { Alert, AlertDescription, AlertIcon, AlertTitle, Box, Code, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import type { StandardProfileOutcome } from './standardProfile';

/** The outcome in plain words, shown on the new provider's page. */
export function StandardProfileNotice({ outcome }: { outcome: StandardProfileOutcome }) {
  const { t, lookup } = useI18n();
  let status: 'success' | 'warning';
  let title: string;
  let body;
  switch (outcome.kind) {
    case 'ready':
      status = 'success';
      title = t('standardProfile.readyTitle');
      body = <Text>{t('standardProfile.ready', { name: outcome.name })}</Text>;
      break;
    case 'needsModel':
      status = 'warning';
      title = t('standardProfile.needsModelTitle');
      body = (
        <>
          <Text>{t('standardProfile.needsModel')}</Text>
          <Code mt={1}>{outcome.command}</Code>
          <Text mt={1}>{t('standardProfile.retestHint')}</Text>
        </>
      );
      break;
    case 'failed':
      status = 'warning';
      title = t('standardProfile.failedTitle');
      body = (
        <>
          {outcome.error !== null && (
            <Text>{lookup(`testError.${outcome.error.code}`) ?? outcome.error.message}</Text>
          )}
          <Text>{t('standardProfile.failed')}</Text>
          <Text mt={1}>{t('standardProfile.retestHint')}</Text>
        </>
      );
      break;
    case 'notCreated':
      status = 'warning';
      title = t('standardProfile.failedTitle');
      body = <Text>{t('standardProfile.notCreated')}</Text>;
      break;
  }
  return (
    <Alert status={status} borderRadius="md" alignItems="flex-start" data-testid="standard-profile">
      <AlertIcon />
      <Box>
        <AlertTitle>{title}</AlertTitle>
        <AlertDescription>{body}</AlertDescription>
      </Box>
    </Alert>
  );
}

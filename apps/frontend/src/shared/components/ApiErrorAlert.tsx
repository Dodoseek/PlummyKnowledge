import { Alert, AlertDescription, AlertIcon, AlertTitle, Box, Code, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import type { ApiError } from '../api/errors';
import { messageFor } from '../api/messages';

interface ApiErrorAlertProps {
  error: ApiError;
  title?: string;
  /** A message chosen by the feature (e.g. by its own error codes); by default the translated one by `code`. */
  message?: string;
}

export function ApiErrorAlert({ error, title, message }: ApiErrorAlertProps) {
  const { t, lookup } = useI18n();
  return (
    <Alert status="error" borderRadius="md" alignItems="flex-start">
      <AlertIcon />
      <Box>
        <AlertTitle>{title ?? t('common.requestFailed')}</AlertTitle>
        <AlertDescription>
          <Text>{message ?? messageFor(error, lookup)}</Text>
          {error.correlationId && (
            <Text fontSize="sm" mt={1}>
              {t('common.requestId')} <Code>{error.correlationId}</Code>
            </Text>
          )}
        </AlertDescription>
      </Box>
    </Alert>
  );
}

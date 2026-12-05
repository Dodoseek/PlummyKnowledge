import { Alert, AlertDescription, AlertIcon, AlertTitle, Box, Button, Code, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import type { ApiError } from '../api/errors';
import { messageFor } from '../api/messages';

interface ApiErrorAlertProps {
  error: ApiError;
  title?: string;
  /** A message chosen by the feature (e.g. by its own error codes); by default the translated one by `code`. */
  message?: string;
  /** Shows "Try again" inside the alert. */
  onRetry?: () => void;
}

/** A failed request: a title, the reason, the request ID to quote to support and, when useful, "Try again". */
export function ApiErrorAlert({ error, title, message, onRetry }: ApiErrorAlertProps) {
  const { t, lookup } = useI18n();
  return (
    <Alert status="error" alignItems="flex-start">
      <AlertIcon />
      <Box minW={0} flex="1">
        <AlertTitle>{title ?? t('common.requestFailed')}</AlertTitle>
        <AlertDescription display="block">
          <Text>{message ?? messageFor(error, lookup)}</Text>
          {error.correlationId && (
            <Text fontSize="sm" mt={1}>
              {t('common.requestId')} <Code>{error.correlationId}</Code>
            </Text>
          )}
          {onRetry !== undefined && (
            <Button size="sm" mt={3} onClick={onRetry} w={{ base: 'full', md: 'auto' }}>
              {t('common.tryAgain')}
            </Button>
          )}
        </AlertDescription>
      </Box>
    </Alert>
  );
}

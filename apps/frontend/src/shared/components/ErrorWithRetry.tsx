import { Button, Stack } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import type { ApiError } from '../api/errors';
import { ApiErrorAlert } from './ApiErrorAlert';

interface ErrorWithRetryProps {
  error: ApiError;
  title: string;
  onRetry: () => void;
}

export function ErrorWithRetry({ error, title, onRetry }: ErrorWithRetryProps) {
  const { t } = useI18n();
  return (
    <Stack spacing={4} align="flex-start">
      <ApiErrorAlert error={error} title={title} />
      <Button onClick={onRetry} variant="outline">
        {t('common.tryAgain')}
      </Button>
    </Stack>
  );
}

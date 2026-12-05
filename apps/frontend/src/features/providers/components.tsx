import { Alert, AlertDescription, AlertIcon, AlertTitle, Badge, Box, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import type { Provider, TestError } from './providersApi';

export function EnabledBadge({ enabled }: { enabled: boolean }) {
  const { t } = useI18n();
  return (
    <Badge colorScheme={enabled ? 'green' : 'gray'}>
      {enabled ? t('providers.enabled') : t('providers.disabled')}
    </Badge>
  );
}

export function LastTestBadge({ lastTest }: { lastTest: Provider['last_test'] }) {
  const { t } = useI18n();
  if (lastTest === null) return <Badge>{t('providers.notTested')}</Badge>;
  return (
    <Badge colorScheme={lastTest.status === 'ok' ? 'green' : 'red'} title={lastTest.error_code ?? undefined}>
      {lastTest.status === 'ok' ? t('providers.connected') : t('providers.failed')}
    </Badge>
  );
}

/** The key itself is never available to the browser after it was saved; only a masked hint is. */
export function KeySummary({ provider }: { provider: Provider }) {
  const { t } = useI18n();
  if (!provider.has_secret) return <Text color="fg.subtle">{t('providers.noKey')}</Text>;
  return <Text fontFamily="mono">{provider.secret_hint ?? t('providers.keySet')}</Text>;
}

/** Outcome of a connection or embedding test. Errors carry only a typed code and a fixed message. */
export function TestOutcome({
  ok,
  title,
  details,
  error,
}: {
  ok: boolean;
  title: string;
  details?: string | undefined;
  error: TestError | null;
}) {
  const { lookup } = useI18n();
  return (
    <Alert
      status={ok ? 'success' : 'error'}
      borderRadius="md"
      alignItems="flex-start"
      data-testid="test-outcome"
    >
      <AlertIcon />
      <Box>
        <AlertTitle>{title}</AlertTitle>
        <AlertDescription>
          {error !== null && (
            <Text>
              {lookup(`testError.${error.code}`) ?? error.message}{' '}
              <Text as="span" color="fg.subtle">
                ({error.code})
              </Text>
            </Text>
          )}
          {details !== undefined && <Text>{details}</Text>}
        </AlertDescription>
      </Box>
    </Alert>
  );
}

import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Flex,
  Heading,
  List,
  ListItem,
  Spinner,
  Stack,
  Text,
} from '@chakra-ui/react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { useGetReadinessQuery, type CheckStatus } from './healthApi';

const CHECK_NAMES: Record<string, string> = { database: 'PostgreSQL', redis: 'Redis' };
const CHECK_LABELS: Record<string, MessageKey> = { migrations: 'health.migrations' };

function StatusBadge({ status }: { status: CheckStatus }) {
  const { t } = useI18n();
  return (
    <Badge colorScheme={status === 'ok' ? 'green' : 'red'}>
      {status === 'ok' ? t('health.ok') : t('health.failed')}
    </Badge>
  );
}

/** Shows whether the backend is reachable and ready (readiness endpoint). */
export function SystemStatusCard() {
  const { t } = useI18n();
  const { data, error, isLoading, isFetching, refetch } = useGetReadinessQuery();
  const checkLabel = (name: string) => {
    const key = CHECK_LABELS[name];
    return key !== undefined ? t(key) : (CHECK_NAMES[name] ?? name);
  };

  return (
    <Card variant="outline">
      <CardHeader pb={0}>
        <Flex align="center" justify="space-between" gap={4}>
          <Heading size="md">{t('health.title')}</Heading>
          <Button
            size="sm"
            onClick={() => {
              void refetch();
            }}
            isLoading={isFetching}
            loadingText={t('health.checking')}
          >
            {t('health.refresh')}
          </Button>
        </Flex>
      </CardHeader>
      <CardBody>
        {isLoading ? (
          <Flex align="center" gap={3} role="status">
            <Spinner size="sm" />
            <Text>{t('health.checkingBackend')}</Text>
          </Flex>
        ) : error ? (
          <ApiErrorAlert error={toApiError(error)} title={t('health.unavailable')} />
        ) : data ? (
          <Stack spacing={3}>
            <Flex align="center" gap={2}>
              <Text fontWeight="semibold">{t('health.backend')}</Text>
              <Badge
                colorScheme={data.status === 'ready' ? 'green' : 'orange'}
                data-testid="readiness-status"
              >
                {data.status === 'ready' ? t('health.ready') : t('health.notReady')}
              </Badge>
            </Flex>
            {data.checks && (
              <List spacing={1} aria-label={t('health.checks')}>
                {Object.entries(data.checks).map(([name, status]) => (
                  <ListItem key={name}>
                    <Flex align="center" gap={2}>
                      <Text minW="12rem">{checkLabel(name)}</Text>
                      <StatusBadge status={status} />
                    </Flex>
                  </ListItem>
                ))}
              </List>
            )}
          </Stack>
        ) : null}
      </CardBody>
    </Card>
  );
}

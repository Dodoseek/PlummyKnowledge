import { Badge, Card, CardBody, Flex, Heading, HStack, Progress, Stack, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import { LockIcon } from '../../shared/components/icons';
import { formatMoney } from './format';
import type { UsageLimit } from './usageApi';

function barColor(limit: UsageLimit): string {
  if (limit.used_percent >= 100) return limit.hard ? 'red' : 'orange';
  if (limit.used_percent >= 80) return 'orange';
  return 'brand';
}

/** One limit: what it applies to, how it acts, the month's spend against it. */
export function LimitRow({ limit, name }: { limit: UsageLimit; name: string }) {
  const { t, locale } = useI18n();
  const reached = limit.used_percent >= 100;
  return (
    <Stack spacing={1.5} data-testid="usage-limit">
      <Flex justify="space-between" gap={3} align="center" wrap="wrap">
        <HStack spacing={2} minW={0} flexWrap="wrap" rowGap={1}>
          {limit.hard && <LockIcon boxSize={4} color="fg.muted" aria-hidden="true" />}
          <Text fontWeight="medium" minW={0} overflowWrap="anywhere">
            {name}
          </Text>
          <Badge colorScheme={limit.hard ? 'purple' : 'gray'} borderRadius="full" px={2} textTransform="none">
            {limit.hard ? t('usage.limit.hard') : t('usage.limit.soft')}
          </Badge>
          {reached && (
            <Badge
              colorScheme={limit.hard ? 'red' : 'orange'}
              borderRadius="full"
              px={2}
              textTransform="none"
            >
              {limit.hard ? t('usage.limit.stopped') : t('usage.limit.over')}
            </Badge>
          )}
        </HStack>
        <Text fontSize="sm" color="fg.muted" whiteSpace="nowrap">
          {t('usage.limit.spentOf', {
            spent: formatMoney(limit.spent, locale),
            amount: formatMoney(limit.amount, locale),
          })}
        </Text>
      </Flex>
      <Progress
        value={Math.min(limit.used_percent, 100)}
        colorScheme={barColor(limit)}
        size="sm"
        borderRadius="full"
        aria-label={t('usage.limit.used', { name, percent: limit.used_percent })}
      />
    </Stack>
  );
}

/** The month's spending limits next to the chart; nothing to show without limits. */
export function LimitsCard({
  limits,
  name,
  month,
}: {
  limits: UsageLimit[];
  name: (limit: UsageLimit) => string;
  /** "December 2026": limits count calendar months in UTC. */
  month: string;
}) {
  const { t } = useI18n();
  // The fullest first: what is about to stop or notify matters most.
  const sorted = [...limits].sort((a, b) => b.used_percent - a.used_percent);
  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={4}>
          <Stack spacing={0}>
            <Heading as="h2" size="md">
              {t('usage.limit.title')}
            </Heading>
            <Text fontSize="sm" color="fg.muted">
              {t('usage.limit.subtitle', { month })}
            </Text>
          </Stack>
          {sorted.length === 0 ? (
            <Text color="fg.subtle">{t('usage.limit.none')}</Text>
          ) : (
            sorted.map((limit) => <LimitRow key={limit.id} limit={limit} name={name(limit)} />)
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

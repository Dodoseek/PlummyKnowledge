import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Button,
  Card,
  CardBody,
  Flex,
  Heading,
  HStack,
  Progress,
  Stack,
  Text,
} from '@chakra-ui/react';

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
export function LimitRow({
  limit,
  name,
  detailed = false,
  onEdit,
}: {
  limit: UsageLimit;
  name: string;
  /** The Limits tab also says when and how it notifies. */
  detailed?: boolean;
  onEdit?: (() => void) | undefined;
}) {
  const { t, locale } = useI18n();
  const reached = limit.used_percent >= 100;
  const thresholds = new Intl.ListFormat(locale, { type: 'conjunction' }).format(
    limit.thresholds.map((value) => `${String(value)} %`),
  );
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
        <HStack spacing={3}>
          <Text fontSize="sm" color="fg.muted" whiteSpace="nowrap">
            {t('usage.limit.spentOf', {
              spent: formatMoney(limit.spent, locale),
              amount: formatMoney(limit.amount, locale),
            })}
          </Text>
          {onEdit !== undefined && (
            <Button size="sm" variant="ghost" aria-label={t('usage.limit.editOf', { name })} onClick={onEdit}>
              {t('usage.limit.edit')}
            </Button>
          )}
        </HStack>
      </Flex>
      <Progress
        value={Math.min(limit.used_percent, 100)}
        colorScheme={barColor(limit)}
        size="sm"
        borderRadius="full"
        aria-label={t('usage.limit.used', { name, percent: limit.used_percent })}
      />
      {detailed && (
        <Text fontSize="sm" color="fg.subtle">
          {limit.notify_email
            ? t('usage.limit.notifiesEmail', { thresholds })
            : t('usage.limit.notifies', { thresholds })}
        </Text>
      )}
    </Stack>
  );
}

/** The month's spending limits: next to the chart, or in full on the Limits tab. */
export function LimitsCard({
  limits,
  name,
  month,
  detailed = false,
  onCreate,
  onEdit,
}: {
  limits: UsageLimit[];
  name: (limit: UsageLimit) => string;
  /** "December 2026": limits count calendar months in UTC. */
  month: string;
  detailed?: boolean;
  /** Only for `providers.manage`; the backend checks it again. */
  onCreate?: (() => void) | undefined;
  onEdit?: ((limit: UsageLimit) => void) | undefined;
}) {
  const { t } = useI18n();
  // The fullest first: what is about to stop or notify matters most.
  const sorted = [...limits].sort((a, b) => b.used_percent - a.used_percent);
  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={4}>
          <Flex justify="space-between" gap={3} align="flex-start" wrap="wrap">
            <Stack spacing={0}>
              <Heading as="h2" size="md">
                {t('usage.limit.title')}
              </Heading>
              <Text fontSize="sm" color="fg.muted">
                {detailed ? t('usage.limit.subtitleFull', { month }) : t('usage.limit.subtitle', { month })}
              </Text>
            </Stack>
            {onCreate !== undefined && (
              <Button size="sm" variant="outline" onClick={onCreate}>
                {t('usage.limit.set')}
              </Button>
            )}
          </Flex>
          {detailed && (
            <Alert status="info" borderRadius="md">
              <AlertIcon />
              <AlertDescription>{t('usage.limit.estimateNote')}</AlertDescription>
            </Alert>
          )}
          {sorted.length === 0 ? (
            <Text color="fg.subtle">{t('usage.limit.none')}</Text>
          ) : (
            sorted.map((limit) => (
              <LimitRow
                key={limit.id}
                limit={limit}
                name={name(limit)}
                detailed={detailed}
                onEdit={
                  onEdit === undefined
                    ? undefined
                    : () => {
                        onEdit(limit);
                      }
                }
              />
            ))
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

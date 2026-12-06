import {
  Badge,
  Box,
  Button,
  Card,
  CardBody,
  Flex,
  Heading,
  Link,
  Progress,
  Skeleton,
  Stack,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
} from '@chakra-ui/react';
import type { ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { formatCompact, formatMoney, formatRequestCost, isZero, totalTokens } from './format';
import { groupName, operationName } from './labels';
import {
  useGetUsageBreakdownQuery,
  useGetUsagePricesQuery,
  useListUsageEventsQuery,
  type StatsParams,
  type UsageEvent,
  type UsageSummary,
} from './usageApi';

/** Provider types that run on the organization's own servers: their calls cost compute time, not money. */
const LOCAL_PROVIDER_TYPES = ['ollama'];
const EVENTS_PAGE = 50;

function PanelCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={4}>
          <Stack spacing={0}>
            <Heading as="h2" size="md">
              {title}
            </Heading>
            {subtitle !== undefined && (
              <Text fontSize="sm" color="fg.muted">
                {subtitle}
              </Text>
            )}
          </Stack>
          {children}
        </Stack>
      </CardBody>
    </Card>
  );
}

function useComputeTime(): (ms: number) => string {
  const { locale } = useI18n();
  return (ms) => {
    const [unit, value] =
      ms >= 3_600_000
        ? ['hour', ms / 3_600_000]
        : ms >= 60_000
          ? ['minute', ms / 60_000]
          : ['second', ms / 1000];
    return new Intl.NumberFormat(locale, {
      style: 'unit',
      unit,
      unitDisplay: 'short',
      maximumFractionDigits: 1,
    }).format(value);
  };
}

function EventTokens({ event }: { event: UsageEvent }) {
  const { t, formatNumber } = useI18n();
  if (event.tokens_unknown || event.input_tokens === null)
    return (
      <Text as="span" color="fg.subtle">
        {t('usage.events.tokensUnknown')}
      </Text>
    );
  return <>{`${formatNumber(event.input_tokens)} / ${formatNumber(event.output_tokens ?? 0)}`}</>;
}

function EventsTable({ params }: { params: StatsParams }) {
  const { t, lookup, locale } = useI18n();
  const pager = useCursorPager();
  const events = useListUsageEventsQuery({
    ...params,
    limit: EVENTS_PAGE,
    ...(pager.cursor !== undefined && { cursor: pager.cursor }),
  });
  const time = new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'medium' });
  if (events.isError)
    return <ApiErrorAlert error={toApiError(events.error)} title={t('usage.events.failed')} />;
  if (events.data === undefined) return <Skeleton h="200px" borderRadius="lg" />;
  if (events.data.items.length === 0) return <Text color="fg.subtle">{t('usage.events.empty')}</Text>;
  return (
    <Stack spacing={3}>
      <TableContainer overflowX="auto">
        <Table size="sm" data-testid="usage-events">
          <Thead>
            <Tr>
              <Th>{t('usage.events.time')}</Th>
              <Th>{t('usage.events.operation')}</Th>
              <Th>{t('usage.events.model')}</Th>
              <Th isNumeric>{t('usage.events.tokens')}</Th>
              <Th isNumeric>{t('usage.events.cost')}</Th>
            </Tr>
          </Thead>
          <Tbody>
            {events.data.items.map((event) => (
              <Tr key={event.id} data-testid="usage-event">
                <Td whiteSpace="nowrap">{time.format(new Date(event.occurred_at))}</Td>
                <Td>
                  <Flex gap={2} align="center" wrap="wrap">
                    {operationName(event.operation, lookup)}
                    {event.status !== 'succeeded' && (
                      <Badge colorScheme={event.status === 'failed' ? 'red' : 'gray'} textTransform="none">
                        {event.status === 'failed' && event.error_code !== null
                          ? groupName('error_code', event.error_code, null, t, lookup)
                          : (lookup(`usageStatus.${event.status}`) ?? event.status)}
                      </Badge>
                    )}
                  </Flex>
                </Td>
                <Td fontFamily="mono" fontSize="xs">
                  {event.model_id}
                </Td>
                <Td isNumeric whiteSpace="nowrap">
                  <EventTokens event={event} />
                </Td>
                <Td isNumeric whiteSpace="nowrap">
                  {event.estimated_cost === null ? (
                    <Text as="span" color="fg.subtle">
                      {t('usage.events.noPrice')}
                    </Text>
                  ) : (
                    formatRequestCost(event.estimated_cost, locale)
                  )}
                </Td>
              </Tr>
            ))}
          </Tbody>
        </Table>
      </TableContainer>
      <Pager pager={pager} nextCursor={events.data.next_cursor} />
    </Stack>
  );
}

/** "Usage": the period's tokens by kind and its latest provider calls, newest first. */
export function EventsPanel({ params, summary }: { params: StatsParams; summary: UsageSummary }) {
  const { t, formatNumber, locale } = useI18n();
  const totals = summary.current.totals;
  return (
    <PanelCard
      title={t('usage.events.title')}
      subtitle={t('usage.events.tokenSummary', {
        total: formatNumber(totalTokens(totals)),
        input: formatCompact(totals.input_tokens, locale),
        cached: formatCompact(totals.cached_input_tokens, locale),
        output: formatCompact(totals.output_tokens, locale),
      })}
    >
      {/* A new period or filter starts from the first page. */}
      <EventsTable key={JSON.stringify(params)} params={params} />
    </PanelCard>
  );
}

/** "Errors": failed calls of the period by their typed code. */
export function ErrorsPanel({ params, summary }: { params: StatsParams; summary: UsageSummary }) {
  const { t, lookup, formatNumber } = useI18n();
  const errors = summary.current.totals.errors;
  const breakdown = useGetUsageBreakdownQuery(
    { ...params, status: ['failed'], group_by: 'error_code', limit: 50 },
    { skip: errors === 0 },
  );
  let content: ReactNode;
  if (errors === 0) content = <Text color="fg.subtle">{t('usage.errors.none')}</Text>;
  else if (breakdown.isError)
    content = <ApiErrorAlert error={toApiError(breakdown.error)} title={t('usage.errors.failed')} />;
  else if (breakdown.data === undefined) content = <Skeleton h="120px" borderRadius="lg" />;
  else
    content = (
      <Stack spacing={3}>
        {breakdown.data.items.map((item) => {
          const name = item.other ? t('usage.other') : groupName('error_code', item.key, null, t, lookup);
          const count = item.totals.requests;
          return (
            <Stack key={item.key ?? 'other'} spacing={1} data-testid="usage-error">
              <Flex justify="space-between" gap={3}>
                <Text>{name}</Text>
                <Text fontWeight="semibold">{formatNumber(count)}</Text>
              </Flex>
              <Progress
                value={(count / errors) * 100}
                colorScheme="red"
                size="xs"
                borderRadius="full"
                aria-label={t('usage.errors.share', { name, count })}
              />
            </Stack>
          );
        })}
      </Stack>
    );
  return (
    <PanelCard
      title={t('usage.errors.title')}
      subtitle={t('usage.tile.errorRate', {
        rate: formatNumber(
          summary.current.totals.requests === 0 ? 0 : (errors / summary.current.totals.requests) * 100,
          { maximumFractionDigits: 2 },
        ),
      })}
    >
      {content}
    </PanelCard>
  );
}

/** "Prompt caching": how much input the providers served from their cache, and what it saved. */
export function CachingPanel({ summary }: { summary: UsageSummary }) {
  const { t, locale, formatNumber } = useI18n();
  const totals = summary.current.totals;
  const share = totals.input_tokens === 0 ? 0 : (totals.cached_input_tokens / totals.input_tokens) * 100;
  return (
    <PanelCard title={t('usage.caching.title')} subtitle={t('usage.caching.hint')}>
      {totals.input_tokens === 0 ? (
        <Text color="fg.subtle">{t('usage.caching.none')}</Text>
      ) : (
        <Flex gap={8} wrap="wrap" data-testid="usage-caching">
          <Stack spacing={0}>
            <Text fontSize="sm" color="fg.muted">
              {t('usage.caching.share')}
            </Text>
            <Heading as="p" size="lg">
              {formatNumber(share, { maximumFractionDigits: 1 })} %
            </Heading>
            <Text fontSize="sm" color="fg.subtle">
              {t('usage.caching.tokens', {
                cached: formatCompact(totals.cached_input_tokens, locale),
                input: formatCompact(totals.input_tokens, locale),
              })}
            </Text>
          </Stack>
          <Stack spacing={0}>
            <Text fontSize="sm" color="fg.muted">
              {t('usage.caching.saved')}
            </Text>
            <Heading as="p" size="lg">
              ≈ {formatMoney(totals.cached_savings, locale)}
            </Heading>
          </Stack>
        </Flex>
      )}
    </PanelCard>
  );
}

/** "Local models": models served by the organization's own servers, by tokens and compute time. */
export function LocalModelsPanel({ params }: { params: StatsParams }) {
  const { t, locale } = useI18n();
  const computeTime = useComputeTime();
  const breakdown = useGetUsageBreakdownQuery({
    ...params,
    provider_type: LOCAL_PROVIDER_TYPES,
    group_by: 'model',
    limit: 50,
  });
  let content: ReactNode;
  if (breakdown.isError)
    content = <ApiErrorAlert error={toApiError(breakdown.error)} title={t('usage.breakdown.failed')} />;
  else if (breakdown.data === undefined) content = <Skeleton h="120px" borderRadius="lg" />;
  else if (breakdown.data.items.length === 0)
    content = <Text color="fg.subtle">{t('usage.local.none')}</Text>;
  else
    content = (
      <TableContainer overflowX="auto">
        <Table size="sm" data-testid="usage-local">
          <Thead>
            <Tr>
              <Th>{t('usage.events.model')}</Th>
              <Th isNumeric>{t('usage.breakdown.tokens')}</Th>
              <Th isNumeric>{t('usage.local.compute')}</Th>
              <Th isNumeric>{t('usage.events.cost')}</Th>
            </Tr>
          </Thead>
          <Tbody>
            {breakdown.data.items.map((item) => (
              <Tr key={item.key ?? 'other'}>
                <Td fontFamily={item.other ? 'inherit' : 'mono'} fontSize="sm">
                  {item.other ? t('usage.other') : (item.key ?? '')}
                </Td>
                <Td isNumeric>{formatCompact(totalTokens(item.totals), locale)}</Td>
                <Td isNumeric>{computeTime(item.totals.compute_ms)}</Td>
                <Td isNumeric>
                  {isZero(item.totals.cost_total)
                    ? t('usage.local.free')
                    : formatMoney(item.totals.cost_total, locale)}
                </Td>
              </Tr>
            ))}
          </Tbody>
        </Table>
      </TableContainer>
    );
  return (
    <PanelCard title={t('usage.local.title')} subtitle={t('usage.local.hint')}>
      {content}
    </PanelCard>
  );
}

function QualityRow({ label, value, children }: { label: string; value: string; children?: ReactNode }) {
  return (
    <Flex
      justify="space-between"
      gap={3}
      wrap="wrap"
      align="center"
      py={2}
      borderBottomWidth="1px"
      borderColor="border.subtle"
      _last={{ borderBottomWidth: 0 }}
      data-testid="usage-quality"
    >
      <Box minW={0}>
        <Text>{label}</Text>
        {children}
      </Box>
      <Text fontWeight="semibold">{value}</Text>
    </Flex>
  );
}

/** "Data quality": how much of the statistics rests on reported counters, prices and billing. */
export function DataQualityPanel({
  summary,
  providerName,
  onOpenPrices,
}: {
  summary: UsageSummary;
  providerName: (id: string) => string;
  onOpenPrices: () => void;
}) {
  const { t, lookup, formatNumber } = useI18n();
  const prices = useGetUsagePricesQuery();
  const completeness = summary.completeness;
  const percent = (share: number) => `${formatNumber(share * 100, { maximumFractionDigits: 1 })} %`;
  const failing = completeness.billing.filter((state) => state.error_code !== null);
  return (
    <PanelCard title={t('usage.quality.title')} subtitle={t('usage.quality.hint')}>
      <Stack spacing={0}>
        <QualityRow
          label={t('usage.quality.reported')}
          value={percent(1 - completeness.tokens_unknown_share)}
        />
        <QualityRow
          label={t('usage.quality.unpricedShare')}
          value={percent(completeness.unpriced_token_share)}
        />
        <QualityRow
          label={t('usage.quality.unpricedModels')}
          value={prices.data === undefined ? '…' : formatNumber(prices.data.unpriced.length)}
        >
          {prices.data !== undefined && prices.data.unpriced.length > 0 && (
            <Text fontSize="sm" color="fg.muted" fontFamily="mono">
              {prices.data.unpriced.map((model) => model.model_id).join(', ')}
            </Text>
          )}
          {prices.data !== undefined && prices.data.unpriced.length > 0 && (
            <Button size="sm" variant="link" color="fg.accent" onClick={onOpenPrices}>
              {t('usage.prices.set')}
            </Button>
          )}
        </QualityRow>
        {failing.map((state) => (
          <QualityRow
            key={`${state.provider_id}:${state.scope}`}
            label={t('usage.quality.billingFailed', { provider: providerName(state.provider_id) })}
            value={lookup(`billingError.${state.error_code ?? ''}`) ?? state.error_code ?? ''}
          >
            <Link
              as={RouterLink}
              to={`/admin/providers/${state.provider_id}`}
              fontSize="sm"
              color="fg.accent"
            >
              {t('usage.quality.checkSettings')}
            </Link>
          </QualityRow>
        ))}
      </Stack>
      {prices.isError && <ApiErrorAlert error={toApiError(prices.error)} title={t('usage.prices.failed')} />}
    </PanelCard>
  );
}

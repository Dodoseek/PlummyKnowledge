import {
  Button,
  ButtonGroup,
  Card,
  CardBody,
  Flex,
  FormControl,
  FormLabel,
  Heading,
  HStack,
  Select,
  Skeleton,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n, type Translate } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { ChartLegend, SourceLegend, TimeChart, type ChartMode } from './charts/TimeChart';
import { formatCompact, formatMoney, formatMoneyShort, percentChange, toNumber, totalTokens } from './format';
import { bucketLabel, groupName } from './labels';
import { formatPeriod } from './period';
import { chartSeries } from './series';
import {
  useGetUsageTimeseriesQuery,
  type SeriesGroup,
  type StatsParams,
  type UsageSummary,
  type UsageInterval,
  type UsageTimeseries,
} from './usageApi';

const GROUPS = ['provider', 'model', 'operation'] as const;
const COST_METRICS: ['cost_total', 'cost_billed', 'cost_estimate'] = [
  'cost_total',
  'cost_billed',
  'cost_estimate',
];

/** "Billed for 3 of 5 days, estimate for the rest": how much of the total the providers have billed. */
function sourceCaption(summary: UsageSummary, data: UsageTimeseries | undefined, t: Translate): string {
  const source = summary.current.totals.cost_source;
  if (source !== 'mixed') return t(`usage.total.${source}`);
  if (data?.interval !== 'day' || data.series.length === 0) return t('usage.total.mixed');
  const days = data.series[0]?.points.length ?? 0;
  const billed = Array.from({ length: days }, (_, index) =>
    data.series.some((series) => series.points[index]?.source !== 'estimate'),
  ).filter(Boolean).length;
  return t('usage.total.billedDays', { billed, days });
}

export function ChangeLine({ current, previous }: { current: number; previous: number }) {
  const { t, formatNumber } = useI18n();
  const change = percentChange(current, previous);
  if (change === null)
    return (
      <Text fontSize="sm" color="fg.subtle">
        {t('usage.change.none')}
      </Text>
    );
  const arrow = change > 0 ? '▲' : change < 0 ? '▼' : '■';
  return (
    <Text fontSize="sm" color="fg.muted" data-testid="usage-change">
      {t('usage.change.vsPrevious', { change: `${arrow} ${formatNumber(Math.abs(change))} %` })}
    </Text>
  );
}

/** The spend of the period: total with its source, change, and the chart by bucket. */
export function SpendCard({
  params,
  interval,
  summary,
}: {
  params: StatsParams;
  interval: UsageInterval;
  summary: UsageSummary;
}) {
  const { t, lookup, locale } = useI18n();
  const [group, setGroup] = useState<SeriesGroup | ''>('');
  const [mode, setMode] = useState<ChartMode>('line');
  const series = useGetUsageTimeseriesQuery({
    ...params,
    interval,
    metrics: COST_METRICS,
    ...(group !== '' && { group_by: group }),
  });
  const current = summary.current.totals;
  const data = series.data;
  const lines =
    data === undefined
      ? []
      : chartSeries(
          data,
          (item) => (group === '' ? t('usage.spend') : groupName(group, item.group, item.label, t, lookup)),
          t,
          locale,
        );
  const buckets = data?.series[0]?.points.map((point) => point.bucket_start) ?? [];
  const hasBilled =
    data?.series.some((item) => item.points.some((point) => point.source !== 'estimate')) ?? false;

  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={5}>
          <Flex justify="space-between" gap={4} wrap="wrap" align="flex-start">
            <Stack spacing={1}>
              <Text fontSize="sm" color="fg.muted">
                {t('usage.totalSpend')}
              </Text>
              <Heading as="p" size="xl" data-testid="usage-total">
                {formatMoney(current.cost_total, locale)}
              </Heading>
              <Text fontSize="sm" color="fg.muted" data-testid="usage-source">
                {sourceCaption(summary, data, t)}
              </Text>
              <ChangeLine
                current={toNumber(current.cost_total)}
                previous={toNumber(summary.previous.totals.cost_total)}
              />
            </Stack>
            <HStack spacing={3} align="flex-end" flexWrap="wrap" rowGap={2}>
              <FormControl w="auto">
                <FormLabel fontSize="sm" mb={1}>
                  {t('usage.groupBy')}
                </FormLabel>
                <Select
                  size="sm"
                  value={group}
                  onChange={(event) => {
                    setGroup(event.target.value as SeriesGroup | '');
                  }}
                >
                  <option value="">{t('usage.group.none')}</option>
                  {GROUPS.map((value) => (
                    <option key={value} value={value}>
                      {t(`usage.group.${value}`)}
                    </option>
                  ))}
                </Select>
              </FormControl>
              <ButtonGroup
                size="sm"
                isAttached
                variant="outline"
                role="group"
                aria-label={t('usage.chartType')}
              >
                {(['line', 'bars'] as const).map((value) => (
                  <Button
                    key={value}
                    aria-pressed={mode === value}
                    bg={mode === value ? 'bg.active' : 'transparent'}
                    onClick={() => {
                      setMode(value);
                    }}
                  >
                    {t(`usage.chart.${value}`)}
                  </Button>
                ))}
              </ButtonGroup>
            </HStack>
          </Flex>
          {series.isError && (
            <ApiErrorAlert error={toApiError(series.error)} title={t('usage.chartFailed')} />
          )}
          {series.isFetching && data === undefined && <Skeleton h="240px" borderRadius="lg" />}
          {data !== undefined && (
            <>
              <TimeChart
                buckets={buckets}
                bucketLabel={(bucket, short) => bucketLabel(bucket, data.interval, locale, short)}
                series={lines}
                mode={mode}
                formatAxis={(value) => formatMoneyShort(value, locale)}
                ariaLabel={t('usage.chartLabel', {
                  period: formatPeriod(params, locale),
                  total: formatMoney(current.cost_total, locale),
                })}
                tableCaption={t('usage.chartTable')}
              />
              <Flex justify="space-between" gap={3} wrap="wrap">
                {lines.length > 1 ? <ChartLegend series={lines} /> : <span />}
                {hasBilled ? (
                  <SourceLegend
                    billed={t('usage.legend.billed')}
                    estimate={t('usage.legend.estimate')}
                    mode={mode}
                  />
                ) : (
                  <Text fontSize="sm" color="fg.subtle">
                    {t('usage.legend.estimateOnly')}
                  </Text>
                )}
              </Flex>
            </>
          )}
          <Text fontSize="sm" color="fg.subtle">
            {t('usage.tokensCaption', {
              tokens: formatCompact(totalTokens(current), locale),
              period: formatPeriod(params, locale),
            })}
          </Text>
        </Stack>
      </CardBody>
    </Card>
  );
}

import { Card, CardBody, Flex, Heading, Skeleton, Stack, Text } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { TimeChart } from './charts/TimeChart';
import { formatCompact, formatMoney, formatMoneyShort, totalTokens } from './format';
import { bucketLabel, groupName } from './labels';
import { LimitRow } from './LimitsCard';
import { parseDate, presetPeriod, todayUtc } from './period';
import { chartSeries } from './series';
import {
  useGetMyUsageBreakdownQuery,
  useGetMyUsageSummaryQuery,
  useGetMyUsageTimeseriesQuery,
} from './usageApi';

const TOP_ASSISTANTS = 3;

/**
 * "My usage" on My account: one's own AI use this month (UTC), by the price list's estimate, with one's personal
 * limit if there is one. The API takes the user from the session only (`/me/usage/*`).
 */
export function MyUsageCard() {
  const { t, lookup, locale, formatNumber } = useI18n();
  const today = todayUtc();
  const month = presetPeriod('thisMonth', today);
  const summary = useGetMyUsageSummaryQuery(month);
  const used = (summary.data?.current.totals.requests ?? 0) > 0;
  const series = useGetMyUsageTimeseriesQuery(
    { ...month, interval: 'day', metrics: ['cost_total'] },
    { skip: !used },
  );
  const assistants = useGetMyUsageBreakdownQuery(
    { ...month, group_by: 'assistant', limit: TOP_ASSISTANTS },
    { skip: !used },
  );
  const monthName = new Intl.DateTimeFormat(locale, {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(parseDate(today));

  let content;
  if (summary.isError) {
    content = <ApiErrorAlert error={toApiError(summary.error)} title={t('usage.my.failed')} />;
  } else if (summary.data === undefined) {
    content = <Skeleton h="120px" borderRadius="lg" />;
  } else {
    const totals = summary.data.current.totals;
    const data = series.data;
    content = (
      <Stack spacing={5}>
        {used ? (
          <Stack spacing={1}>
            <Heading as="p" size="lg" data-testid="my-usage-total">
              {t('usage.my.total', {
                tokens: formatCompact(totalTokens(totals), locale),
                cost: formatMoney(totals.cost_total, locale),
              })}
            </Heading>
            <Text fontSize="sm" color="fg.muted">
              {t('usage.my.requests', { count: formatNumber(totals.requests) })}
            </Text>
          </Stack>
        ) : (
          <Text color="fg.subtle">{t('usage.my.none')}</Text>
        )}
        {summary.data.limit !== null && <LimitRow limit={summary.data.limit} name={t('usage.my.limit')} />}
        {used && data !== undefined && (
          <TimeChart
            buckets={data.series[0]?.points.map((point) => point.bucket_start) ?? []}
            bucketLabel={(bucket, short) => bucketLabel(bucket, 'day', locale, short)}
            series={chartSeries(data, () => t('usage.my.spend'), t, locale)}
            mode="bars"
            formatAxis={(value) => formatMoneyShort(value, locale)}
            ariaLabel={t('usage.my.chartLabel', {
              month: monthName,
              total: formatMoney(totals.cost_total, locale),
            })}
            tableCaption={t('usage.chartTable')}
          />
        )}
        {used && assistants.data !== undefined && assistants.data.items.length > 0 && (
          <Stack spacing={2}>
            <Text fontWeight="semibold">{t('usage.my.byAssistant', { count: TOP_ASSISTANTS })}</Text>
            {assistants.data.items
              .filter((item) => !item.other)
              .map((item) => (
                <Flex
                  key={item.key ?? 'deleted'}
                  justify="space-between"
                  gap={3}
                  data-testid="my-usage-assistant"
                >
                  <Text minW={0} color={item.label === null ? 'fg.muted' : 'inherit'}>
                    {groupName('assistant', item.key, item.label, t, lookup)}
                  </Text>
                  <Text fontWeight="medium" whiteSpace="nowrap">
                    {formatMoney(item.totals.cost_total, locale)}
                  </Text>
                </Flex>
              ))}
          </Stack>
        )}
      </Stack>
    );
  }

  return (
    <Card>
      <CardBody>
        <Stack spacing={4}>
          <Stack spacing={0}>
            <Heading as="h2" size="md">
              {t('usage.my.title')}
            </Heading>
            <Text fontSize="sm" color="fg.muted">
              {t('usage.my.subtitle', { month: monthName })}
            </Text>
          </Stack>
          {content}
        </Stack>
      </CardBody>
    </Card>
  );
}

import {
  Badge,
  Button,
  Card,
  CardBody,
  Heading,
  SimpleGrid,
  Skeleton,
  Stack,
  Tab,
  TabList,
  TabPanel,
  TabPanels,
  Tabs,
  Text,
} from '@chakra-ui/react';
import { useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { BarChartIcon } from '../../shared/components/icons';
import { EmptyState, PageHeader } from '../../shared/components/layout';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { BreakdownCard } from './BreakdownCard';
import { formatCompact, formatMoney, toNumber, totalTokens } from './format';
import { LimitDialog, type LimitEditing } from './LimitDialog';
import { LimitsCard } from './LimitsCard';
import { useLimitNames, useProviderName } from './limitNames';
import { PricesPanel } from './PricesPanel';
import { CachingPanel, DataQualityPanel, ErrorsPanel, EventsPanel, LocalModelsPanel } from './UsagePanels';
import { parseDate, presetPeriod, todayUtc } from './period';
import { ChangeLine, SpendCard } from './SpendCard';
import { activeFilters, filtersToParams, NO_FILTERS, type FilterState, type PeriodState } from './filters';
import { UsageToolbar } from './UsageToolbar';
import {
  useGetUsageSummaryQuery,
  useListUsageLimitsQuery,
  type StatsParams,
  type UsageInterval,
  type UsageLimit,
  type UsageSummary,
} from './usageApi';

/** The dashboards of the page, kept in `?tab=` so a link or a reload opens the same one. */
type UsageTab =
  'costs' | 'overview' | 'usage' | 'limits' | 'errors' | 'caching' | 'local' | 'quality' | 'prices';
const TABS: UsageTab[] = [
  'costs',
  'overview',
  'usage',
  'limits',
  'errors',
  'caching',
  'local',
  'quality',
  'prices',
];

function StatTile({ label, value, children }: { label: string; value: string; children?: ReactNode }) {
  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={1}>
          <Text fontSize="sm" color="fg.muted">
            {label}
          </Text>
          <Heading as="p" size="lg" data-testid="usage-tile-value">
            {value}
          </Heading>
          {children}
        </Stack>
      </CardBody>
    </Card>
  );
}

function OverviewPanel({ summary }: { summary: UsageSummary }) {
  const { t, locale, formatNumber } = useI18n();
  const current = summary.current.totals;
  const previous = summary.previous.totals;
  const errorRate = current.requests === 0 ? 0 : (current.errors / current.requests) * 100;
  return (
    <SimpleGrid columns={{ base: 1, sm: 2, lg: 4 }} spacing={4} data-testid="usage-overview">
      <StatTile label={t('usage.tile.spend')} value={formatMoney(current.cost_total, locale)}>
        <ChangeLine current={toNumber(current.cost_total)} previous={toNumber(previous.cost_total)} />
      </StatTile>
      <StatTile label={t('usage.tile.tokens')} value={formatCompact(totalTokens(current), locale)}>
        <ChangeLine current={totalTokens(current)} previous={totalTokens(previous)} />
      </StatTile>
      <StatTile label={t('usage.tile.requests')} value={formatNumber(current.requests)}>
        <ChangeLine current={current.requests} previous={previous.requests} />
      </StatTile>
      <StatTile label={t('usage.tile.errors')} value={formatNumber(current.errors)}>
        <Text fontSize="sm" color="fg.muted">
          {t('usage.tile.errorRate', {
            rate: formatNumber(errorRate, { maximumFractionDigits: 2 }),
          })}
        </Text>
      </StatTile>
    </SimpleGrid>
  );
}

function UsageDashboard() {
  const { t, locale, formatNumber } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();
  const today = todayUtc();
  const [periodState, setPeriodState] = useState<PeriodState>(() => ({
    preset: '30d',
    period: presetPeriod('30d', today),
  }));
  const [interval, setBucketInterval] = useState<UsageInterval>('auto');
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS);
  const params: StatsParams = { ...periodState.period, ...filtersToParams(filters) };
  const summary = useGetUsageSummaryQuery(params);
  const limits = useListUsageLimitsQuery();
  const limitName = useLimitNames(periodState.period);
  const providerName = useProviderName(periodState.period);
  const canManageLimits = useHasPermission(PERMISSIONS.providersManage);
  const [editing, setEditing] = useState<LimitEditing | null>(null);
  const limitItems = limits.data?.items ?? [];
  const createLimit = canManageLimits
    ? () => {
        setEditing({});
      }
    : undefined;
  const editLimit = canManageLimits
    ? (limit: UsageLimit) => {
        setEditing({ limit, name: limitName(limit) });
      }
    : undefined;
  const tab = TABS.find((value) => value === searchParams.get('tab')) ?? 'costs';
  const month = new Intl.DateTimeFormat(locale, { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
    parseDate(today),
  );
  const changePeriod = (next: PeriodState) => {
    setPeriodState(next);
    // Hourly buckets exist only for short periods; anything else falls back to automatic.
    if (interval === 'hour') setBucketInterval('auto');
  };

  const openTab = (id: UsageTab) => {
    setSearchParams(
      (current) => {
        if (id === 'costs') current.delete('tab');
        else current.set('tab', id);
        return current;
      },
      { replace: true },
    );
  };

  // What the statistics tabs show instead of the statistics; the Limits tab does not depend on the period.
  let placeholder: ReactNode = null;
  if (summary.isError) {
    placeholder = <ApiErrorAlert error={toApiError(summary.error)} title={t('usage.loadFailed')} />;
  } else if (summary.data === undefined) {
    placeholder = (
      <Stack spacing={4} data-testid="usage-loading">
        <Skeleton h="320px" borderRadius="xl" />
        <Skeleton h="200px" borderRadius="xl" />
      </Stack>
    );
  } else if (summary.data.current.totals.requests === 0) {
    placeholder = (
      <Card variant="outline">
        <CardBody>
          <EmptyState
            icon={<BarChartIcon boxSize={6} />}
            text={
              <>
                <Text as="span" display="block" fontWeight="semibold" color="fg.default">
                  {t('usage.empty.title')}
                </Text>
                {t('usage.empty.hint')}
              </>
            }
            action={
              activeFilters(filters) > 0 ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setFilters(NO_FILTERS);
                  }}
                >
                  {t('usage.filter.reset')}
                </Button>
              ) : undefined
            }
          />
        </CardBody>
      </Card>
    );
  }
  const withStats = (render: (data: UsageSummary) => ReactNode): ReactNode =>
    placeholder ?? (summary.data === undefined ? null : render(summary.data));

  const panels: Record<UsageTab, ReactNode> = {
    costs: withStats((data) => (
      <Stack spacing={6}>
        <SpendCard params={params} interval={interval} summary={data} />
        <LimitsCard
          limits={limitItems}
          name={limitName}
          month={month}
          onCreate={createLimit}
          onEdit={editLimit}
        />
        <BreakdownCard
          params={params}
          limits={limitItems}
          onSetLimit={
            canManageLimits
              ? (target) => {
                  setEditing({ target });
                }
              : undefined
          }
          onEditLimit={
            canManageLimits
              ? (limit, name) => {
                  setEditing({ limit, name });
                }
              : undefined
          }
        />
      </Stack>
    )),
    overview: withStats((data) => <OverviewPanel summary={data} />),
    usage: withStats((data) => <EventsPanel params={params} summary={data} />),
    errors: withStats((data) => <ErrorsPanel params={params} summary={data} />),
    caching: withStats((data) => <CachingPanel summary={data} />),
    local: withStats(() => <LocalModelsPanel params={params} />),
    quality: withStats((data) => (
      <DataQualityPanel
        summary={data}
        providerName={providerName}
        onOpenPrices={() => {
          openTab('prices');
        }}
      />
    )),
    prices: <PricesPanel period={periodState.period} canManage={canManageLimits} />,
    limits: limits.isError ? (
      <ApiErrorAlert error={toApiError(limits.error)} title={t('usage.limit.loadFailed')} />
    ) : (
      <LimitsCard
        limits={limitItems}
        name={limitName}
        month={month}
        detailed
        onCreate={createLimit}
        onEdit={editLimit}
      />
    ),
  };
  const errorCount = summary.data?.current.totals.errors ?? 0;
  const content = (
    <Tabs
      index={TABS.indexOf(tab)}
      onChange={(index) => {
        openTab(TABS[index] ?? 'costs');
      }}
      isLazy
    >
      <TabList overflowX="auto" overflowY="hidden" sx={{ scrollbarWidth: 'none' }}>
        {TABS.map((value) => (
          <Tab key={value} whiteSpace="nowrap" flexShrink={0}>
            {t(`usage.tab.${value}`)}
            {value === 'errors' && errorCount > 0 && (
              <Badge ml={2} colorScheme="red" borderRadius="full" px={2}>
                {formatNumber(errorCount)}
              </Badge>
            )}
          </Tab>
        ))}
      </TabList>
      <TabPanels>
        {TABS.map((value) => (
          <TabPanel key={value} px={0} pt={6}>
            {panels[value]}
          </TabPanel>
        ))}
      </TabPanels>
    </Tabs>
  );

  return (
    <Stack spacing={6}>
      <PageHeader title={t('usage.title')} description={t('usage.description')} />
      <UsageToolbar
        periodState={periodState}
        today={today}
        interval={interval}
        filters={filters}
        onPeriod={changePeriod}
        onInterval={setBucketInterval}
        onFilters={setFilters}
      />
      {content}
      <LimitDialog
        editing={editing}
        limits={limitItems}
        onClose={() => {
          setEditing(null);
        }}
      />
    </Stack>
  );
}

/** `/admin/usage`: AI spend and tokens of the installation (ADR-031 §8). The API checks `usage.read` again. */
export function UsagePage() {
  return (
    <RequirePermission permission={PERMISSIONS.usageRead}>
      <UsageDashboard />
    </RequirePermission>
  );
}

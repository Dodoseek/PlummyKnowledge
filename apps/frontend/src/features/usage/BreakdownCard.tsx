import {
  Box,
  Button,
  Card,
  CardBody,
  Flex,
  Heading,
  Skeleton,
  Stack,
  Tab,
  Table,
  TableContainer,
  TabList,
  Tabs,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
} from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { Sparkline } from './charts/TimeChart';
import { formatCompact, formatMoney, toNumber, totalTokens } from './format';
import { itemName } from './labels';
import type { LimitTarget } from './limitForm';
import {
  useGetUsageBreakdownQuery,
  type BreakdownGroup,
  type BreakdownItem,
  type LimitScope,
  type StatsParams,
  type UsageLimit,
} from './usageApi';

const TABS = ['provider', 'model', 'assistant', 'user', 'knowledge_base', 'operation'] as const;
type BreakdownTab = (typeof TABS)[number];
/** Groups a spending limit can be set on (ADR-031 §9). */
const LIMIT_SCOPES: Partial<Record<BreakdownGroup, LimitScope>> = {
  provider: 'provider',
  assistant: 'assistant',
  user: 'user',
};

function limitOf(group: BreakdownGroup, item: BreakdownItem, limits: UsageLimit[]): UsageLimit | undefined {
  const scope = LIMIT_SCOPES[group];
  if (scope === undefined || item.key === null) return undefined;
  return limits.find((limit) => limit.scope === scope && limit.scope_id === item.key);
}

/** Spend by provider, model, assistant, person, knowledge base or operation, with a trend line per row. */
export function BreakdownCard({
  params,
  limits,
  onSetLimit,
  onEditLimit,
}: {
  params: StatsParams;
  limits: UsageLimit[];
  /** Only for `providers.manage`; the backend checks it again. */
  onSetLimit?: ((target: LimitTarget) => void) | undefined;
  onEditLimit?: ((limit: UsageLimit, name: string) => void) | undefined;
}) {
  const { t, lookup, locale } = useI18n();
  const [group, setGroup] = useState<BreakdownTab>('provider');
  const breakdown = useGetUsageBreakdownQuery({ ...params, group_by: group });
  const withLimits = LIMIT_SCOPES[group] !== undefined;
  const rows = breakdown.data?.items ?? [];
  const limitCell = (item: BreakdownItem, name: string) => {
    const limit = limitOf(group, item, limits);
    const scope = LIMIT_SCOPES[group];
    if (limit !== undefined) {
      const amount = formatMoney(limit.amount, locale);
      if (onEditLimit === undefined) return amount;
      return (
        <Button
          variant="link"
          size="sm"
          aria-label={t('usage.limit.editOf', { name })}
          onClick={() => {
            onEditLimit(limit, name);
          }}
        >
          {amount}
        </Button>
      );
    }
    if (onSetLimit === undefined || scope === undefined || item.other || item.key === null) return '—';
    const scopeId = item.key;
    return (
      <Button
        variant="link"
        size="sm"
        aria-label={t('usage.limit.setFor', { name })}
        onClick={() => {
          onSetLimit({ scope, scopeId, name });
        }}
      >
        {t('usage.limit.set')}
      </Button>
    );
  };

  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={4}>
          <Heading as="h2" size="md">
            {t('usage.breakdown.title')}
          </Heading>
          <Tabs
            index={TABS.indexOf(group)}
            onChange={(index) => {
              setGroup(TABS[index] ?? 'provider');
            }}
            size="sm"
          >
            <TabList overflowX="auto" overflowY="hidden" sx={{ scrollbarWidth: 'none' }}>
              {TABS.map((value) => (
                <Tab key={value} whiteSpace="nowrap" flexShrink={0}>
                  {t(`usage.breakdown.${value}`)}
                </Tab>
              ))}
            </TabList>
          </Tabs>
          {breakdown.isError && (
            <ApiErrorAlert error={toApiError(breakdown.error)} title={t('usage.breakdown.failed')} />
          )}
          {breakdown.isFetching && breakdown.data === undefined && <Skeleton h="160px" borderRadius="lg" />}
          {breakdown.data !== undefined && rows.length === 0 && (
            <Text color="fg.subtle">{t('usage.breakdown.empty')}</Text>
          )}
          {rows.length > 0 && (
            <>
              <TableContainer whiteSpace="normal" display={{ base: 'none', md: 'block' }}>
                <Table size="sm" data-testid="usage-breakdown">
                  <Thead>
                    <Tr>
                      <Th>{t('usage.breakdown.name')}</Th>
                      <Th>{t('usage.breakdown.trend')}</Th>
                      <Th isNumeric>{t('usage.breakdown.periodSpend')}</Th>
                      <Th isNumeric>{t('usage.breakdown.monthSpend')}</Th>
                      <Th isNumeric>{t('usage.breakdown.tokens')}</Th>
                      {withLimits && <Th isNumeric>{t('usage.breakdown.limit')}</Th>}
                    </Tr>
                  </Thead>
                  <Tbody>
                    {rows.map((item) => {
                      const name = itemName(group, item, t, lookup);
                      return (
                        <Tr key={item.key ?? 'other'} data-testid="usage-breakdown-row">
                          <Td
                            fontWeight="medium"
                            color={item.label === null && !item.other ? 'fg.muted' : 'inherit'}
                          >
                            {name}
                          </Td>
                          <Td>
                            <Sparkline
                              values={item.sparkline.map((value) => toNumber(value))}
                              label={t('usage.breakdown.trendOf', { name })}
                            />
                          </Td>
                          <Td isNumeric fontWeight="semibold">
                            {formatMoney(item.totals.cost_total, locale)}
                          </Td>
                          <Td isNumeric>{formatMoney(item.month_cost, locale)}</Td>
                          <Td isNumeric>{formatCompact(totalTokens(item.totals), locale)}</Td>
                          {withLimits && <Td isNumeric>{limitCell(item, name)}</Td>}
                        </Tr>
                      );
                    })}
                  </Tbody>
                </Table>
              </TableContainer>
              {/* A phone gets one card per row instead of a table that scrolls sideways. */}
              <Stack spacing={3} display={{ base: 'flex', md: 'none' }}>
                {rows.map((item) => {
                  const name = itemName(group, item, t, lookup);
                  return (
                    <Box
                      key={item.key ?? 'other'}
                      borderWidth="1px"
                      borderColor="border.subtle"
                      borderRadius="lg"
                      p={3}
                    >
                      <Flex justify="space-between" gap={3} align="center">
                        <Text fontWeight="semibold" minW={0}>
                          {name}
                        </Text>
                        <Sparkline
                          values={item.sparkline.map((value) => toNumber(value))}
                          label={t('usage.breakdown.trendOf', { name })}
                        />
                      </Flex>
                      <Flex justify="space-between" mt={1} fontSize="sm" color="fg.muted" gap={2} wrap="wrap">
                        <Text>
                          {t('usage.breakdown.periodShort', {
                            amount: formatMoney(item.totals.cost_total, locale),
                          })}
                        </Text>
                        <Text>
                          {t('usage.breakdown.tokensShort', {
                            tokens: formatCompact(totalTokens(item.totals), locale),
                          })}
                        </Text>
                      </Flex>
                      {withLimits && (
                        <Flex justify="space-between" mt={1} fontSize="sm" color="fg.muted" gap={2}>
                          <Text>{t('usage.breakdown.limit')}</Text>
                          <Box>{limitCell(item, name)}</Box>
                        </Flex>
                      )}
                    </Box>
                  );
                })}
              </Stack>
            </>
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

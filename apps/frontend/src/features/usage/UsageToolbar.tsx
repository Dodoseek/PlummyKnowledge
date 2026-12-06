import {
  Badge,
  Box,
  Button,
  ButtonGroup,
  Card,
  CardBody,
  Drawer,
  DrawerBody,
  DrawerCloseButton,
  DrawerContent,
  DrawerFooter,
  DrawerHeader,
  DrawerOverlay,
  Flex,
  FormControl,
  FormLabel,
  HStack,
  IconButton,
  Input,
  Select,
  SimpleGrid,
  Stack,
  Text,
  useBreakpointValue,
  useDisclosure,
} from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';
import { config } from '../../shared/config/env';
import { ChevronLeftIcon, ChevronRightIcon, DownloadIcon, FilterIcon } from '../../shared/components/icons';
import { activeFilters, filtersToParams, NO_FILTERS, type FilterState, type PeriodState } from './filters';
import { groupName, operationName } from './labels';
import { formatPeriod, isValidPeriod, PERIOD_PRESETS, periodDays, presetPeriod, shiftPeriod } from './period';
import {
  toQuery,
  useGetUsageBreakdownQuery,
  USAGE_OPERATIONS,
  type BreakdownGroup,
  type UsageInterval,
  type UsagePeriod,
} from './usageApi';

const INTERVALS: UsageInterval[] = ['auto', 'hour', 'day', 'week', 'month'];
/** Hourly buckets are offered for at most a week (API_CONTRACTS §2.19). */
const MAX_HOURLY_DAYS = 7;

/**
 * The choices of a filter: what was used in the period (top 50), named by the backend. Nothing else is asked
 * for, so the page needs only `usage.read`.
 */
function useChoices(group: BreakdownGroup, period: UsagePeriod) {
  const { t, lookup } = useI18n();
  const result = useGetUsageBreakdownQuery({ ...period, group_by: group, limit: 50 });
  return (result.data?.items ?? [])
    .filter((item) => !item.other && item.key !== null)
    .map((item) => ({ value: item.key ?? '', name: groupName(group, item.key, item.label, t, lookup) }));
}

function FilterSelects({
  period,
  filters,
  onChange,
}: {
  period: UsagePeriod;
  filters: FilterState;
  onChange: (next: FilterState) => void;
}) {
  const { t, lookup } = useI18n();
  const providers = useChoices('provider', period);
  const models = useChoices('model', period);
  const assistants = useChoices('assistant', period);
  const users = useChoices('user', period);
  const select = (
    key: keyof FilterState,
    label: string,
    all: string,
    choices: { value: string; name: string }[],
  ) => (
    <FormControl key={key}>
      <FormLabel fontSize="sm" mb={1}>
        {label}
      </FormLabel>
      <Select
        size="sm"
        value={filters[key]}
        onChange={(event) => {
          onChange({ ...filters, [key]: event.target.value });
        }}
      >
        <option value="">{all}</option>
        {/* A chosen value stays offered even when the period no longer has it. */}
        {filters[key] !== '' && !choices.some((choice) => choice.value === filters[key]) && (
          <option value={filters[key]}>{filters[key]}</option>
        )}
        {choices.map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.name}
          </option>
        ))}
      </Select>
    </FormControl>
  );
  return (
    <SimpleGrid columns={{ base: 1, md: 3, lg: 5 }} spacing={3}>
      {select('provider', t('usage.filter.provider'), t('usage.filter.allProviders'), providers)}
      {select('model', t('usage.filter.model'), t('usage.filter.allModels'), models)}
      {select('assistant', t('usage.filter.assistant'), t('usage.filter.allAssistants'), assistants)}
      {select('user', t('usage.filter.user'), t('usage.filter.allUsers'), users)}
      {select(
        'operation',
        t('usage.filter.operation'),
        t('usage.filter.allOperations'),
        USAGE_OPERATIONS.map((code) => ({ value: code, name: operationName(code, lookup) })),
      )}
    </SimpleGrid>
  );
}

function PeriodPicker({
  state,
  today,
  onChange,
}: {
  state: PeriodState;
  today: string;
  onChange: (next: PeriodState) => void;
}) {
  const { t, locale } = useI18n();
  const { period } = state;
  const next = shiftPeriod(period, 1, today);
  const canGoForward = period.to < today && isValidPeriod(next, today);
  return (
    <Stack spacing={3}>
      <HStack spacing={2} flexWrap="wrap" rowGap={2}>
        <IconButton
          aria-label={t('usage.period.previous')}
          icon={<ChevronLeftIcon boxSize={5} />}
          size="sm"
          variant="outline"
          onClick={() => {
            onChange({ preset: 'custom', period: shiftPeriod(period, -1, today) });
          }}
        />
        <Text fontWeight="semibold" minW="32" textAlign="center" data-testid="usage-period">
          {formatPeriod(period, locale)}
        </Text>
        <IconButton
          aria-label={t('usage.period.next')}
          icon={<ChevronRightIcon boxSize={5} />}
          size="sm"
          variant="outline"
          isDisabled={!canGoForward}
          onClick={() => {
            onChange({ preset: 'custom', period: next });
          }}
        />
      </HStack>
      <Flex gap={2} wrap="wrap">
        {PERIOD_PRESETS.map((preset) => (
          <Button
            key={preset}
            size="sm"
            borderRadius="full"
            variant={state.preset === preset ? 'solid' : 'outline'}
            colorScheme={state.preset === preset ? 'brand' : 'gray'}
            aria-pressed={state.preset === preset}
            onClick={() => {
              onChange({ preset, period: presetPeriod(preset, today) });
            }}
          >
            {t(`usage.period.${preset}`)}
          </Button>
        ))}
        <Button
          size="sm"
          borderRadius="full"
          variant={state.preset === 'custom' ? 'solid' : 'outline'}
          colorScheme={state.preset === 'custom' ? 'brand' : 'gray'}
          aria-pressed={state.preset === 'custom'}
          onClick={() => {
            onChange({ preset: 'custom', period });
          }}
        >
          {t('usage.period.custom')}
        </Button>
      </Flex>
      {state.preset === 'custom' && (
        <HStack spacing={3} align="flex-end" flexWrap="wrap" rowGap={2}>
          {(['from', 'to'] as const).map((edge) => (
            <FormControl key={edge} maxW="44">
              <FormLabel fontSize="sm" mb={1}>
                {t(`usage.period.${edge}`)}
              </FormLabel>
              <Input
                size="sm"
                type="date"
                max={today}
                value={period[edge]}
                onChange={(event) => {
                  const candidate = { ...period, [edge]: event.target.value };
                  // Only a period the API accepts replaces the current one.
                  if (isValidPeriod(candidate, today)) onChange({ preset: 'custom', period: candidate });
                }}
              />
            </FormControl>
          ))}
        </HStack>
      )}
    </Stack>
  );
}

function IntervalPicker({
  interval,
  period,
  onChange,
}: {
  interval: UsageInterval;
  period: UsagePeriod;
  onChange: (next: UsageInterval) => void;
}) {
  const { t } = useI18n();
  return (
    <ButtonGroup size="sm" isAttached variant="outline" role="group" aria-label={t('usage.interval.label')}>
      {INTERVALS.map((value) => (
        <Button
          key={value}
          aria-pressed={interval === value}
          bg={interval === value ? 'bg.active' : 'transparent'}
          isDisabled={value === 'hour' && periodDays(period) > MAX_HOURLY_DAYS}
          onClick={() => {
            onChange(value);
          }}
        >
          {t(`usage.interval.${value}`)}
        </Button>
      ))}
    </ButtonGroup>
  );
}

/** The CSV of the period's events (the backend audits the export and allows 5 an hour). */
function exportUrl(period: UsagePeriod, filters: FilterState): string {
  const query = new URLSearchParams(
    Object.entries(toQuery({ ...period, ...filtersToParams(filters) })).map(([name, value]) => [
      name,
      String(value),
    ]),
  );
  return `${config.apiBaseUrl}/usage/export.csv?${query.toString()}`;
}

/** Period, bucket size, filters and export: on a phone the filters open in a drawer. */
export function UsageToolbar({
  periodState,
  today,
  interval,
  filters,
  onPeriod,
  onInterval,
  onFilters,
}: {
  periodState: PeriodState;
  today: string;
  interval: UsageInterval;
  filters: FilterState;
  onPeriod: (next: PeriodState) => void;
  onInterval: (next: UsageInterval) => void;
  onFilters: (next: FilterState) => void;
}) {
  const { t } = useI18n();
  const drawer = useDisclosure();
  const phone = useBreakpointValue({ base: true, md: false }, { ssr: false }) ?? false;
  const count = activeFilters(filters);
  const filterSelects = <FilterSelects period={periodState.period} filters={filters} onChange={onFilters} />;
  return (
    <Card variant="outline">
      <CardBody>
        <Stack spacing={4}>
          <Flex gap={4} justify="space-between" wrap="wrap" align="flex-start">
            <PeriodPicker state={periodState} today={today} onChange={onPeriod} />
            <Stack spacing={3} align={{ base: 'stretch', md: 'flex-end' }}>
              <IntervalPicker interval={interval} period={periodState.period} onChange={onInterval} />
              <HStack spacing={2} justify={{ base: 'flex-start', md: 'flex-end' }} flexWrap="wrap">
                {phone && (
                  <Button
                    size="sm"
                    variant="outline"
                    leftIcon={<FilterIcon boxSize={4} />}
                    onClick={drawer.onOpen}
                  >
                    {t('usage.filter.button')}
                    {count > 0 && (
                      <Badge ml={2} borderRadius="full" colorScheme="brand">
                        {count}
                      </Badge>
                    )}
                  </Button>
                )}
                <Button
                  as="a"
                  href={exportUrl(periodState.period, filters)}
                  download
                  size="sm"
                  variant="outline"
                  leftIcon={<DownloadIcon boxSize={4} />}
                >
                  {t('usage.export')}
                </Button>
              </HStack>
            </Stack>
          </Flex>
          {!phone && (
            <Box>
              {filterSelects}
              {count > 0 && (
                <Button
                  mt={2}
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    onFilters(NO_FILTERS);
                  }}
                >
                  {t('usage.filter.reset')}
                </Button>
              )}
            </Box>
          )}
        </Stack>
      </CardBody>
      {phone && (
        <Drawer isOpen={drawer.isOpen} onClose={drawer.onClose} placement="bottom">
          <DrawerOverlay />
          <DrawerContent borderTopRadius="2xl">
            <DrawerCloseButton />
            <DrawerHeader>{t('usage.filter.title')}</DrawerHeader>
            <DrawerBody>{filterSelects}</DrawerBody>
            <DrawerFooter gap={2}>
              <Button
                variant="ghost"
                onClick={() => {
                  onFilters(NO_FILTERS);
                }}
              >
                {t('usage.filter.reset')}
              </Button>
              <Button colorScheme="brand" onClick={drawer.onClose}>
                {t('usage.filter.apply')}
              </Button>
            </DrawerFooter>
          </DrawerContent>
        </Drawer>
      )}
    </Card>
  );
}

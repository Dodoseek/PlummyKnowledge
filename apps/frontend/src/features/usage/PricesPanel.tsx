import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Button,
  Card,
  CardBody,
  Flex,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  Modal,
  ModalBody,
  ModalCloseButton,
  ModalContent,
  ModalFooter,
  ModalHeader,
  ModalOverlay,
  Select,
  SimpleGrid,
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
import { useEffect, useState, type FormEvent } from 'react';

import { useAppDispatch } from '../../app/store/hooks';
import { useI18n } from '../../i18n/context';
import { USAGE_STATS_TAG } from '../../shared/api/baseApi';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PROVIDER_TYPES, providerTypeLabel, type ProviderType } from '../providers/providersApi';
import { formatPrice, isZero } from './format';
import { parsePrice, plainAmount } from './limitForm';
import { isValidPeriod, todayUtc } from './period';
import {
  useCreateUsagePriceMutation,
  useGetUsageJobQuery,
  useGetUsagePricesQuery,
  useRecalculateUsageCostsMutation,
  useUpdateUsagePriceMutation,
  usageApi,
  type ModelPrice,
  type PriceMatch,
  type UnpricedModel,
  type UsagePeriod,
} from './usageApi';

const MATCHES: PriceMatch[] = ['exact', 'prefix', 'any'];
const PARTS = ['input_per_mtok', 'cached_input_per_mtok', 'cache_write_per_mtok', 'output_per_mtok'] as const;
type Part = (typeof PARTS)[number];

function typeName(type: string, lookup: (key: string) => string | undefined): string {
  return providerTypeLabel(type as ProviderType, lookup);
}

/** What the price dialog edits: a current price, or a new one (for a model seen without a price, or any). */
type PriceEditing = { price: ModelPrice } | { model?: UnpricedModel };

function PriceForm({ editing, onClose }: { editing: PriceEditing; onClose: () => void }) {
  const { t, lookup } = useI18n();
  const price = 'price' in editing ? editing.price : undefined;
  const model = 'model' in editing ? editing.model : undefined;
  const [providerType, setProviderType] = useState(price?.provider_type ?? model?.provider_type ?? 'openai');
  const [modelId, setModelId] = useState(price?.model_id ?? model?.model_id ?? '');
  const [match, setMatch] = useState<PriceMatch>(price?.match ?? 'exact');
  const [parts, setParts] = useState<Record<Part, string>>(() => ({
    input_per_mtok: price === undefined ? '' : plainAmount(price.input_per_mtok),
    cached_input_per_mtok:
      price?.cached_input_per_mtok == null ? '' : plainAmount(price.cached_input_per_mtok),
    cache_write_per_mtok: price?.cache_write_per_mtok == null ? '' : plainAmount(price.cache_write_per_mtok),
    output_per_mtok: price?.output_per_mtok == null ? '' : plainAmount(price.output_per_mtok),
  }));
  const [from, setFrom] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [create, creation] = useCreateUsagePriceMutation();
  const [update, updating] = useUpdateUsagePriceMutation();
  const fixedModel = price !== undefined || model !== undefined;
  // An optional part left empty is priced as input.
  const parsed = Object.fromEntries(
    PARTS.map((part) => [part, parts[part].trim() === '' ? null : parsePrice(parts[part])]),
  ) as Record<Part, string | null>;
  // Input is required; another part is wrong only when typed and not a price.
  const bad = (part: Part) =>
    part === 'input_per_mtok' ? parsed[part] === null : parts[part].trim() !== '' && parsed[part] === null;
  const invalid = (part: Part) => submitted && bad(part);
  const modelMissing = match !== 'any' && modelId.trim() === '';
  const failure = creation.error ?? updating.error;

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    const input = parsed.input_per_mtok;
    if (input === null || PARTS.some(bad) || (!fixedModel && modelMissing)) return;
    const body = {
      input_per_mtok: input,
      cached_input_per_mtok: parsed.cached_input_per_mtok,
      cache_write_per_mtok: parsed.cache_write_per_mtok,
      output_per_mtok: parsed.output_per_mtok,
      ...(from !== '' && { effective_from: `${from}T00:00:00Z` }),
    };
    const request =
      price === undefined
        ? create({
            provider_type: providerType,
            model_id: match === 'any' ? '' : modelId.trim(),
            match,
            ...body,
          })
        : update({ id: price.id, parts: body });
    void request
      .unwrap()
      .then(onClose)
      .catch(() => undefined);
  };

  return (
    <form onSubmit={onSubmit} noValidate>
      <ModalBody>
        <Stack spacing={4}>
          {failure !== undefined && (
            <ApiErrorAlert error={toApiError(failure)} title={t('usage.prices.notSaved')} />
          )}
          {fixedModel ? (
            <Stack spacing={0}>
              <Text fontSize="sm" color="fg.muted">
                {typeName(providerType, lookup)}
              </Text>
              <Text
                fontWeight="semibold"
                fontFamily={match === 'any' ? 'inherit' : 'mono'}
                data-testid="price-model"
              >
                {match === 'any' ? t('usage.prices.anyModel') : modelId}
              </Text>
            </Stack>
          ) : (
            <>
              <SimpleGrid columns={{ base: 1, sm: 2 }} spacing={3}>
                <FormControl>
                  <FormLabel>{t('usage.prices.providerType')}</FormLabel>
                  <Select
                    value={providerType}
                    onChange={(event) => {
                      setProviderType(event.target.value);
                    }}
                  >
                    {PROVIDER_TYPES.map((type) => (
                      <option key={type.value} value={type.value}>
                        {typeName(type.value, lookup)}
                      </option>
                    ))}
                  </Select>
                </FormControl>
                <FormControl>
                  <FormLabel>{t('usage.prices.match')}</FormLabel>
                  <Select
                    value={match}
                    onChange={(event) => {
                      setMatch(event.target.value as PriceMatch);
                    }}
                  >
                    {MATCHES.map((value) => (
                      <option key={value} value={value}>
                        {t(`usage.prices.matchName.${value}`)}
                      </option>
                    ))}
                  </Select>
                </FormControl>
              </SimpleGrid>
              {match !== 'any' && (
                <FormControl isRequired isInvalid={submitted && modelMissing}>
                  <FormLabel>{t('usage.prices.model')}</FormLabel>
                  <Input
                    fontFamily="mono"
                    value={modelId}
                    maxLength={200}
                    onChange={(event) => {
                      setModelId(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{t('usage.prices.modelRequired')}</FormErrorMessage>
                </FormControl>
              )}
            </>
          )}
          <SimpleGrid columns={{ base: 1, sm: 2 }} spacing={3}>
            {PARTS.map((part) => (
              <FormControl key={part} isRequired={part === 'input_per_mtok'} isInvalid={invalid(part)}>
                <FormLabel>{t(`usage.prices.part.${part}`)}</FormLabel>
                <Input
                  inputMode="decimal"
                  autoComplete="off"
                  value={parts[part]}
                  placeholder={part === 'input_per_mtok' ? '' : t('usage.prices.asInput')}
                  onChange={(event) => {
                    setParts((current) => ({ ...current, [part]: event.target.value }));
                  }}
                />
                <FormErrorMessage>{t('usage.prices.priceInvalid')}</FormErrorMessage>
              </FormControl>
            ))}
          </SimpleGrid>
          <FormControl>
            <FormLabel>{t('usage.prices.from')}</FormLabel>
            <Input
              type="date"
              maxW="44"
              value={from}
              onChange={(event) => {
                setFrom(event.target.value);
              }}
            />
            <FormHelperText>{t('usage.prices.fromHint')}</FormHelperText>
          </FormControl>
        </Stack>
      </ModalBody>
      <ModalFooter>
        <HStack>
          <Button variant="ghost" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" colorScheme="brand" isLoading={creation.isLoading || updating.isLoading}>
            {t('usage.prices.save')}
          </Button>
        </HStack>
      </ModalFooter>
    </form>
  );
}

/** How long to wait between looks at a running recalculation. */
const JOB_POLL_MS = 2000;

function RecalculationStatus({ id }: { id: string }) {
  const { t, formatNumber, lookup } = useI18n();
  const dispatch = useAppDispatch();
  // The job as last loaded: polling stops once it has finished.
  const known = usageApi.endpoints.getUsageJob.useQueryState(id).data?.status;
  const job = useGetUsageJobQuery(id, {
    pollingInterval: known === 'succeeded' || known === 'failed' ? 0 : JOB_POLL_MS,
  });
  const status = job.data?.status ?? 'queued';
  useEffect(() => {
    // The statistics of the recalculated days change: load them again.
    if (status === 'succeeded') dispatch(usageApi.util.invalidateTags([USAGE_STATS_TAG]));
  }, [status, dispatch]);
  if (status === 'failed')
    return (
      <Alert status="error" borderRadius="md" role="status">
        <AlertIcon />
        <AlertDescription>
          {t('usage.recalc.jobFailed')}{' '}
          {job.data?.error_code != null && (lookup(`error.${job.data.error_code}`) ?? job.data.error_code)}
        </AlertDescription>
      </Alert>
    );
  return (
    <Alert status={status === 'succeeded' ? 'success' : 'info'} borderRadius="md" role="status">
      <AlertIcon />
      <AlertDescription data-testid="recalc-status">
        {status === 'succeeded'
          ? t('usage.recalc.done', { count: formatNumber(job.data?.events_updated ?? 0) })
          : t('usage.recalc.running')}
      </AlertDescription>
    </Alert>
  );
}

function RecalculateForm({ period, onClose }: { period: UsagePeriod; onClose: () => void }) {
  const { t } = useI18n();
  const today = todayUtc();
  const [range, setRange] = useState<UsagePeriod>(period);
  const [recalculate, state] = useRecalculateUsageCostsMutation();
  const valid = isValidPeriod(range, today);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) void recalculate(range);
      }}
      noValidate
    >
      <ModalBody>
        <Stack spacing={4}>
          <Text color="fg.muted">{t('usage.recalc.text')}</Text>
          {state.data !== undefined ? (
            <RecalculationStatus id={state.data.id} />
          ) : (
            <>
              {state.isError && (
                <ApiErrorAlert error={toApiError(state.error)} title={t('usage.recalc.failed')} />
              )}
              <HStack spacing={3} flexWrap="wrap" rowGap={2} align="flex-start">
                {(['from', 'to'] as const).map((edge) => (
                  <FormControl key={edge} maxW="44" isInvalid={!valid}>
                    <FormLabel>{t(`usage.period.${edge}`)}</FormLabel>
                    <Input
                      type="date"
                      max={today}
                      value={range[edge]}
                      onChange={(event) => {
                        setRange((current) => ({ ...current, [edge]: event.target.value }));
                      }}
                    />
                  </FormControl>
                ))}
              </HStack>
              {!valid && <Text color="status.danger">{t('usage.recalc.periodInvalid')}</Text>}
            </>
          )}
        </Stack>
      </ModalBody>
      <ModalFooter>
        {state.data !== undefined ? (
          <Button onClick={onClose}>{t('common.done')}</Button>
        ) : (
          <HStack>
            <Button variant="ghost" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" colorScheme="brand" isLoading={state.isLoading} isDisabled={!valid}>
              {t('usage.recalc.start')}
            </Button>
          </HStack>
        )}
      </ModalFooter>
    </form>
  );
}

function ModelCell({ price }: { price: ModelPrice }) {
  const { t, formatNumber } = useI18n();
  return (
    <Stack spacing={0}>
      <Text fontFamily={price.match === 'any' ? 'inherit' : 'mono'} fontSize="sm">
        {price.match === 'any'
          ? t('usage.prices.anyModel')
          : price.match === 'prefix'
            ? t('usage.prices.prefixModel', { model: price.model_id })
            : price.model_id}
      </Text>
      {price.min_prompt_tokens > 0 && (
        <Text fontSize="xs" color="fg.subtle">
          {t('usage.prices.longPrompt', { tokens: formatNumber(price.min_prompt_tokens) })}
        </Text>
      )}
    </Stack>
  );
}

/** "Price list": what each model costs per million tokens, and models seen without a price. */
export function PricesPanel({ period, canManage }: { period: UsagePeriod; canManage: boolean }) {
  const { t, lookup, locale } = useI18n();
  const prices = useGetUsagePricesQuery();
  const [editing, setEditing] = useState<PriceEditing | null>(null);
  const [recalculating, setRecalculating] = useState(false);
  const free = (price: ModelPrice) =>
    price.provider_type === 'ollama' && isZero(price.input_per_mtok) && isZero(price.output_per_mtok ?? '0');
  const money = (value: string | null) => (value === null ? '—' : formatPrice(value, locale));
  const rows = [...(prices.data?.items ?? [])].sort(
    (a, b) =>
      a.provider_type.localeCompare(b.provider_type) ||
      a.model_id.localeCompare(b.model_id) ||
      a.min_prompt_tokens - b.min_prompt_tokens,
  );
  const close = () => {
    setEditing(null);
  };

  return (
    <Stack spacing={6}>
      {prices.data !== undefined && prices.data.unpriced.length > 0 && (
        <Card variant="outline">
          <CardBody>
            <Stack spacing={3}>
              <Heading as="h2" size="md">
                {t('usage.prices.unpricedTitle')}
              </Heading>
              <Text fontSize="sm" color="fg.muted">
                {t('usage.prices.unpricedHint')}
              </Text>
              {prices.data.unpriced.map((model) => (
                <Flex
                  key={`${model.provider_type}:${model.model_id}`}
                  justify="space-between"
                  gap={3}
                  align="center"
                  wrap="wrap"
                  data-testid="unpriced-model"
                >
                  <Stack spacing={0} minW={0}>
                    <Text fontFamily="mono" fontSize="sm" overflowWrap="anywhere">
                      {model.model_id}
                    </Text>
                    <Text fontSize="xs" color="fg.subtle">
                      {t('usage.prices.unpricedUse', {
                        type: typeName(model.provider_type, lookup),
                        events: model.events,
                      })}
                    </Text>
                  </Stack>
                  {canManage && (
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={t('usage.prices.setFor', { model: model.model_id })}
                      onClick={() => {
                        setEditing({ model });
                      }}
                    >
                      {t('usage.prices.set')}
                    </Button>
                  )}
                </Flex>
              ))}
            </Stack>
          </CardBody>
        </Card>
      )}
      <Card variant="outline">
        <CardBody>
          <Stack spacing={4}>
            <Flex justify="space-between" gap={3} wrap="wrap" align="flex-start">
              <Heading as="h2" size="md">
                {t('usage.prices.title')}
              </Heading>
              {canManage && (
                <HStack spacing={2} flexWrap="wrap">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setRecalculating(true);
                    }}
                  >
                    {t('usage.recalc.button')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setEditing({});
                    }}
                  >
                    {t('usage.prices.add')}
                  </Button>
                </HStack>
              )}
            </Flex>
            <Alert status="info" borderRadius="md">
              <AlertIcon />
              <AlertDescription>{t('usage.prices.note')}</AlertDescription>
            </Alert>
            {prices.isError && (
              <ApiErrorAlert error={toApiError(prices.error)} title={t('usage.prices.failed')} />
            )}
            {prices.data === undefined && !prices.isError && <Skeleton h="200px" borderRadius="lg" />}
            {rows.length > 0 && (
              <TableContainer overflowX="auto">
                <Table size="sm" data-testid="usage-prices">
                  <Thead>
                    <Tr>
                      <Th>{t('usage.prices.providerType')}</Th>
                      <Th>{t('usage.prices.model')}</Th>
                      <Th isNumeric>{t('usage.prices.input')}</Th>
                      <Th isNumeric>{t('usage.prices.cached')}</Th>
                      <Th isNumeric>{t('usage.prices.output')}</Th>
                      <Th>{t('usage.prices.source')}</Th>
                      {canManage && <Th />}
                    </Tr>
                  </Thead>
                  <Tbody>
                    {rows.map((price) => (
                      <Tr key={price.id} data-testid="usage-price">
                        <Td>{typeName(price.provider_type, lookup)}</Td>
                        <Td>
                          <ModelCell price={price} />
                        </Td>
                        {free(price) ? (
                          <Td isNumeric colSpan={3} color="fg.muted">
                            {t('usage.local.free')}
                          </Td>
                        ) : (
                          <>
                            <Td isNumeric>{money(price.input_per_mtok)}</Td>
                            <Td isNumeric>{money(price.cached_input_per_mtok)}</Td>
                            <Td isNumeric>{money(price.output_per_mtok)}</Td>
                          </>
                        )}
                        <Td>
                          <Badge
                            colorScheme={price.source === 'admin' ? 'purple' : 'gray'}
                            textTransform="none"
                            borderRadius="full"
                            px={2}
                          >
                            {t(`usage.prices.sourceName.${price.source}`)}
                          </Badge>
                        </Td>
                        {canManage && (
                          <Td textAlign="end">
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-label={t('usage.prices.editOf', {
                                model: price.match === 'any' ? t('usage.prices.anyModel') : price.model_id,
                              })}
                              onClick={() => {
                                setEditing({ price });
                              }}
                            >
                              {t('usage.limit.edit')}
                            </Button>
                          </Td>
                        )}
                      </Tr>
                    ))}
                  </Tbody>
                </Table>
              </TableContainer>
            )}
          </Stack>
        </CardBody>
      </Card>
      <Modal isOpen={editing !== null} onClose={close} size="lg" scrollBehavior="inside">
        <ModalOverlay />
        <ModalContent>
          <ModalHeader>
            {editing !== null && 'price' in editing
              ? t('usage.prices.editTitle')
              : t('usage.prices.addTitle')}
          </ModalHeader>
          <ModalCloseButton />
          {editing !== null && <PriceForm editing={editing} onClose={close} />}
        </ModalContent>
      </Modal>
      <Modal
        isOpen={recalculating}
        onClose={() => {
          setRecalculating(false);
        }}
      >
        <ModalOverlay />
        <ModalContent>
          <ModalHeader>{t('usage.recalc.title')}</ModalHeader>
          <ModalCloseButton />
          {recalculating && (
            <RecalculateForm
              period={period}
              onClose={() => {
                setRecalculating(false);
              }}
            />
          )}
        </ModalContent>
      </Modal>
    </Stack>
  );
}

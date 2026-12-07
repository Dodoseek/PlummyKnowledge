import {
  Box,
  chakra,
  CircularProgress,
  Flex,
  Popover,
  PopoverBody,
  PopoverContent,
  PopoverTrigger,
  Progress,
  Stack,
  Text,
} from '@chakra-ui/react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { Select } from '../../shared/components/Select';
import type { AssistantModel } from '../assistants/assistantsApi';
import { formatMoney } from '../usage/format';
import { useGetChatLimitsQuery, type ChatLimit } from '../usage/usageApi';

const SCOPE_LABELS: Record<ChatLimit['scope'], MessageKey> = {
  instance: 'chat.limits.scope.instance',
  provider: 'chat.limits.scope.provider',
  assistant: 'chat.limits.scope.assistant',
  user: 'chat.limits.scope.user',
};

const PERIOD_LABELS: Record<ChatLimit['period'], MessageKey> = {
  month: 'chat.limits.monthly',
};

/** The limits that are set, grouped by their period in the order they first come. */
function byPeriod(
  limits: readonly ChatLimit[],
): { period: ChatLimit['period']; resetsAt: string; limits: ChatLimit[] }[] {
  const groups = new Map<
    ChatLimit['period'],
    { period: ChatLimit['period']; resetsAt: string; limits: ChatLimit[] }
  >();
  for (const limit of limits) {
    const group = groups.get(limit.period);
    if (group === undefined)
      groups.set(limit.period, { period: limit.period, resetsAt: limit.resets_at, limits: [limit] });
    else group.limits.push(limit);
  }
  return [...groups.values()];
}

function color(limit: ChatLimit): string {
  if (limit.used_percent >= 100) return limit.hard ? 'red' : 'orange';
  if (limit.used_percent >= 80) return 'orange';
  return 'brand';
}

/** The fullest limit decides the ring: it stops the chat first. */
function fullest(limits: readonly ChatLimit[]): ChatLimit | undefined {
  return limits.reduce<ChatLimit | undefined>(
    (top, limit) => (top === undefined || limit.used_percent > top.used_percent ? limit : top),
    undefined,
  );
}

function LimitLine({ limit }: { limit: ChatLimit }) {
  const { t, locale } = useI18n();
  const label = t(SCOPE_LABELS[limit.scope]);
  return (
    <Stack spacing={1.5} data-testid={`chat-limit-${limit.scope}`}>
      <Text fontSize="sm" sx={{ fontVariantNumeric: 'tabular-nums' }}>
        <chakra.span fontWeight={600}>{label}</chakra.span>{' '}
        <chakra.span color="fg.muted">
          {limit.amount !== null && limit.spent !== null
            ? t('chat.limits.spentOf', {
                spent: formatMoney(limit.spent, locale),
                amount: formatMoney(limit.amount, locale),
                percent: limit.used_percent,
              })
            : t('chat.limits.percent', { percent: limit.used_percent })}
        </chakra.span>
      </Text>
      <Progress
        value={Math.min(limit.used_percent, 100)}
        colorScheme={color(limit)}
        size="xs"
        borderRadius="full"
        aria-label={t('chat.limits.usedOf', {
          name: label,
          percent: limit.used_percent,
        })}
      />
      {limit.hard && limit.used_percent >= 100 && (
        <Text fontSize="xs" color="status.danger">
          {t('chat.limits.stopped')}
        </Text>
      )}
    </Stack>
  );
}

/**
 * How much of the spending limits the next message counts against is used (ADR-038 §3): a ring with the
 * fullest one, and on click the limits that are set: per period its title and reset time, then one line with a
 * bar per limit. A period with no limit set is not shown; nothing at all without limits.
 */
function LimitRing({
  assistantId,
  modelConfigId,
}: {
  assistantId: string;
  modelConfigId: string | undefined;
}) {
  const { t, formatDateTime } = useI18n();
  const limits = useGetChatLimitsQuery({
    assistantId,
    ...(modelConfigId !== undefined && { modelConfigId }),
  });
  const items = limits.data?.items ?? [];
  const top = fullest(items);
  if (top === undefined) return null;
  return (
    <Popover placement="top-end" isLazy>
      <PopoverTrigger>
        <chakra.button
          type="button"
          aria-label={t('chat.limits.label', { percent: top.used_percent })}
          data-testid="chat-limit-ring"
          display="inline-flex"
          alignItems="center"
          justifyContent="center"
          boxSize={8}
          borderRadius="full"
          flexShrink={0}
          _hover={{ bg: 'bg.hover' }}
          _focusVisible={{
            outline: 'none',
            boxShadow: '0 0 0 2px var(--chakra-colors-focus-ring)',
          }}
        >
          <CircularProgress
            value={Math.min(top.used_percent, 100)}
            size="20px"
            thickness="14px"
            color={`${color(top)}.500`}
            trackColor="border.subtle"
            capIsRound
          />
        </chakra.button>
      </PopoverTrigger>
      <PopoverContent aria-label={t('chat.limits.title')} w={{ base: 'calc(100vw - 32px)', sm: '340px' }}>
        <PopoverBody p={4}>
          <Stack spacing={5}>
            {byPeriod(items).map(({ period, resetsAt, limits: group }) => (
              <Stack key={period} spacing={3} data-testid={`chat-limit-period-${period}`}>
                <Flex justify="space-between" align="baseline" gap={3}>
                  <Text fontSize="sm" fontWeight={600}>
                    {t(PERIOD_LABELS[period])}
                  </Text>
                  <Text fontSize="xs" color="fg.subtle" textAlign="right">
                    {t('chat.limits.resets', { at: formatDateTime(resetsAt) })}
                  </Text>
                </Flex>
                {group.map((limit) => (
                  <LimitLine key={limit.scope} limit={limit} />
                ))}
              </Stack>
            ))}
          </Stack>
        </PopoverBody>
      </PopoverContent>
    </Popover>
  );
}

/**
 * Under the message box: the model that answers and, when spending limits apply, how full they are (ADR-038).
 * With one model there is nothing to choose: its name is shown as text.
 */
export function ChatModelBar({
  assistantId,
  models,
  value,
  onChange,
  disabled = false,
}: {
  assistantId: string | null;
  models: readonly AssistantModel[];
  /** The model that will answer; one of `models`. */
  value: string | undefined;
  onChange: (id: string) => void;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  const current = models.find((model) => model.id === value) ?? models.find((model) => model.default);
  if (assistantId === null) return null;
  return (
    <Flex justify="flex-end" align="center" gap={1} mt={1.5} px={2} minH={8} data-testid="chat-model-bar">
      {models.length > 1 ? (
        <Select
          aria-label={t('chat.model')}
          data-testid="chat-model"
          variant="ghost"
          value={current?.id ?? ''}
          onChange={onChange}
          isDisabled={disabled}
          options={models.map((model) => ({
            value: model.id,
            label: model.name,
            ...(model.name !== model.model_id && {
              description: model.model_id,
            }),
          }))}
        />
      ) : (
        current !== undefined && (
          <Box as="span" fontSize="sm" fontWeight={500} color="fg.muted" px={2} data-testid="chat-model">
            {current.name}
          </Box>
        )
      )}
      <LimitRing assistantId={assistantId} modelConfigId={current?.id} />
    </Flex>
  );
}

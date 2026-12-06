import {
  Box,
  Button,
  Checkbox,
  Flex,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  HStack,
  Input,
  InputGroup,
  InputLeftElement,
  Modal,
  ModalBody,
  ModalCloseButton,
  ModalContent,
  ModalFooter,
  ModalHeader,
  ModalOverlay,
  Radio,
  RadioGroup,
  Select,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { BellIcon, LockIcon } from '../../shared/components/icons';
import { useListUsersQuery } from '../admin/adminApi';
import { useListAssistantsQuery } from '../assistants/assistantsApi';
import { useListProvidersQuery } from '../providers/providersApi';
import { hasLimit, parseAmount, plainAmount, thresholdChoices, type LimitTarget } from './limitForm';
import {
  useCreateUsageLimitMutation,
  useDeleteUsageLimitMutation,
  useUpdateUsageLimitMutation,
  type LimitScope,
  type UsageLimit,
} from './usageApi';

const SCOPES: LimitScope[] = ['instance', 'provider', 'assistant', 'user'];

interface Choice {
  value: string;
  name: string;
}

/** The objects of a scope to choose from: providers, assistants or people (found by name or email). */
function useScopeChoices(scope: LimitScope, search: string): { choices: Choice[]; isFetching: boolean } {
  const providers = useListProvidersQuery({}, { skip: scope !== 'provider' });
  const assistants = useListAssistantsQuery({}, { skip: scope !== 'assistant' });
  const users = useListUsersQuery(
    { limit: 20, ...(search.trim() !== '' && { q: search.trim() }) },
    { skip: scope !== 'user' },
  );
  if (scope === 'provider')
    return {
      choices: (providers.data?.items ?? []).map((item) => ({ value: item.id, name: item.name })),
      isFetching: providers.isFetching,
    };
  if (scope === 'assistant')
    return {
      choices: (assistants.data?.items ?? []).map((item) => ({ value: item.id, name: item.name })),
      isFetching: assistants.isFetching,
    };
  if (scope === 'user')
    return {
      choices: (users.data?.items ?? []).map((item) => ({
        value: item.id,
        name: `${item.display_name} (${item.email})`,
      })),
      isFetching: users.isFetching,
    };
  return { choices: [], isFetching: false };
}

function ScopePicker({
  scope,
  scopeId,
  limits,
  onScope,
  onScopeId,
}: {
  scope: LimitScope;
  scopeId: string;
  limits: UsageLimit[];
  onScope: (next: LimitScope) => void;
  onScopeId: (next: string) => void;
}) {
  const { t } = useI18n();
  const [search, setSearch] = useState('');
  const { choices, isFetching } = useScopeChoices(scope, search);
  return (
    <Stack spacing={3}>
      <FormControl>
        <FormLabel>{t('usage.limitForm.appliesTo')}</FormLabel>
        <Select
          value={scope}
          onChange={(event) => {
            onScope(event.target.value as LimitScope);
            onScopeId('');
            setSearch('');
          }}
        >
          {SCOPES.map((value) => (
            <option key={value} value={value}>
              {t(`usage.limitForm.scope.${value}`)}
            </option>
          ))}
        </Select>
        {scope === 'instance' && hasLimit(limits, 'instance', null) && (
          <FormHelperText>{t('usage.limitForm.alreadySet')}</FormHelperText>
        )}
      </FormControl>
      {scope === 'user' && (
        <FormControl>
          <FormLabel>{t('usage.limitForm.findPerson')}</FormLabel>
          <Input
            type="search"
            value={search}
            placeholder={t('usage.limitForm.findPersonHint')}
            onChange={(event) => {
              setSearch(event.target.value);
            }}
          />
        </FormControl>
      )}
      {scope !== 'instance' && (
        <FormControl isRequired>
          <FormLabel>{t(`usage.limitForm.object.${scope}`)}</FormLabel>
          <Select
            value={scopeId}
            placeholder={isFetching ? t('common.loading') : t('usage.limitForm.choose')}
            onChange={(event) => {
              onScopeId(event.target.value);
            }}
          >
            {choices.map((choice) => {
              const taken = hasLimit(limits, scope, choice.value);
              return (
                <option key={choice.value} value={choice.value} disabled={taken}>
                  {taken ? t('usage.limitForm.taken', { name: choice.name }) : choice.name}
                </option>
              );
            })}
          </Select>
          {!isFetching && choices.length === 0 && (
            <FormHelperText>{t('usage.limitForm.nothingToChoose')}</FormHelperText>
          )}
        </FormControl>
      )}
    </Stack>
  );
}

function PolicyOption({
  value,
  title,
  text,
  hard,
}: {
  value: string;
  title: string;
  text: string;
  hard: boolean;
}) {
  return (
    <Box borderWidth="1px" borderColor="border.subtle" borderRadius="lg" p={3}>
      <Radio value={value} alignItems="flex-start">
        <Stack spacing={0.5} ms={1}>
          <HStack spacing={1.5}>
            {hard ? <LockIcon boxSize={4} aria-hidden="true" /> : <BellIcon boxSize={4} aria-hidden="true" />}
            <Text fontWeight="semibold">{title}</Text>
          </HStack>
          <Text fontSize="sm" color="fg.muted">
            {text}
          </Text>
        </Stack>
      </Radio>
    </Box>
  );
}

/** The form of one limit; mounted afresh for every opening, so its state starts from the limit. */
function LimitForm({
  limit,
  target,
  limits,
  onClose,
}: {
  limit: UsageLimit | undefined;
  target: LimitTarget | undefined;
  limits: UsageLimit[];
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [scope, setScope] = useState<LimitScope>(
    // The installation has one limit at most: a second new one starts with a provider.
    limit?.scope ?? target?.scope ?? (hasLimit(limits, 'instance', null) ? 'provider' : 'instance'),
  );
  const [scopeId, setScopeId] = useState(limit?.scope_id ?? target?.scopeId ?? '');
  const [amount, setAmount] = useState(limit === undefined ? '' : plainAmount(limit.amount));
  const [hard, setHard] = useState(limit?.hard ?? false);
  const [thresholds, setThresholds] = useState<number[]>(limit?.thresholds ?? [50, 80, 100]);
  const [notifyEmail, setNotifyEmail] = useState(limit?.notify_email ?? true);
  const [submitted, setSubmitted] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [create, creation] = useCreateUsageLimitMutation();
  const [update, updating] = useUpdateUsageLimitMutation();
  const [remove, removal] = useDeleteUsageLimitMutation();
  const fixed = limit !== undefined || target !== undefined;
  const parsed = parseAmount(amount);
  const objectMissing = scope !== 'instance' && scopeId === '';
  const taken = limit === undefined && hasLimit(limits, scope, scope === 'instance' ? null : scopeId);
  const failure = creation.error ?? updating.error ?? removal.error;

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (parsed === null || thresholds.length === 0 || objectMissing || taken) return;
    const settings = { amount: parsed, hard, thresholds, notify_email: notifyEmail };
    const request =
      limit === undefined
        ? create({ scope, ...(scope !== 'instance' && { scope_id: scopeId }), ...settings })
        : update({ id: limit.id, changes: settings });
    void request
      .unwrap()
      .then(onClose)
      .catch(() => undefined);
  };

  return (
    <form onSubmit={onSubmit} noValidate>
      <ModalBody>
        <Stack spacing={5}>
          {failure !== undefined && (
            <ApiErrorAlert error={toApiError(failure)} title={t('usage.limitForm.notSaved')} />
          )}
          {fixed ? (
            <Stack spacing={0}>
              <Text fontSize="sm" color="fg.muted">
                {t('usage.limitForm.appliesTo')}
              </Text>
              <Text fontWeight="semibold" data-testid="limit-applies-to">
                {target?.name ?? t('usage.limit.instance')}
              </Text>
            </Stack>
          ) : (
            <ScopePicker
              scope={scope}
              scopeId={scopeId}
              limits={limits}
              onScope={setScope}
              onScopeId={setScopeId}
            />
          )}
          {submitted && taken && (
            <Text color="status.danger" role="alert">
              {t('error.usage_limit_exists')}
            </Text>
          )}
          <FormControl isRequired isInvalid={submitted && parsed === null}>
            <FormLabel>{t('usage.limitForm.amount')}</FormLabel>
            <InputGroup maxW="60">
              <InputLeftElement pointerEvents="none" color="fg.muted">
                $
              </InputLeftElement>
              <Input
                inputMode="decimal"
                autoComplete="off"
                value={amount}
                onChange={(event) => {
                  setAmount(event.target.value);
                }}
              />
            </InputGroup>
            <FormHelperText>{t('usage.limitForm.amountHint')}</FormHelperText>
            <FormErrorMessage>{t('usage.limitForm.amountInvalid')}</FormErrorMessage>
          </FormControl>
          <FormControl as="fieldset">
            <FormLabel as="legend">{t('usage.limitForm.whenReached')}</FormLabel>
            <RadioGroup
              value={hard ? 'hard' : 'soft'}
              onChange={(value) => {
                setHard(value === 'hard');
              }}
            >
              <Stack spacing={2}>
                <PolicyOption
                  value="soft"
                  hard={false}
                  title={t('usage.limitForm.soft')}
                  text={t('usage.limitForm.softText')}
                />
                <PolicyOption
                  value="hard"
                  hard
                  title={t('usage.limitForm.hard')}
                  text={t('usage.limitForm.hardText')}
                />
              </Stack>
            </RadioGroup>
          </FormControl>
          <FormControl as="fieldset" isInvalid={submitted && thresholds.length === 0}>
            <FormLabel as="legend">{t('usage.limitForm.notifyAt')}</FormLabel>
            <Flex gap={4} wrap="wrap">
              {thresholdChoices(limit).map((value) => (
                <Checkbox
                  key={value}
                  isChecked={thresholds.includes(value)}
                  onChange={(event) => {
                    setThresholds((current) =>
                      event.target.checked
                        ? [...current, value].sort((a, b) => a - b)
                        : current.filter((item) => item !== value),
                    );
                  }}
                >
                  {t('usage.limitForm.percent', { value })}
                </Checkbox>
              ))}
            </Flex>
            <FormErrorMessage>{t('usage.limitForm.thresholdsRequired')}</FormErrorMessage>
          </FormControl>
          <FormControl as="fieldset">
            <FormLabel as="legend">{t('usage.limitForm.notifyBy')}</FormLabel>
            <Stack spacing={1}>
              <Checkbox isChecked isDisabled>
                {t('usage.limitForm.inApp')}
              </Checkbox>
              <Checkbox
                isChecked={notifyEmail}
                onChange={(event) => {
                  setNotifyEmail(event.target.checked);
                }}
              >
                {t('usage.limitForm.byEmail')}
              </Checkbox>
            </Stack>
            <FormHelperText>{t('usage.limitForm.recipients')}</FormHelperText>
          </FormControl>
        </Stack>
      </ModalBody>
      <ModalFooter>
        <Flex w="full" gap={3} justify="space-between" wrap="wrap">
          {limit === undefined ? (
            <span />
          ) : (
            <Button
              variant={confirmRemove ? 'dangerSolid' : 'danger'}
              isLoading={removal.isLoading}
              onClick={() => {
                if (!confirmRemove) {
                  setConfirmRemove(true);
                  return;
                }
                void remove(limit.id)
                  .unwrap()
                  .then(onClose)
                  .catch(() => undefined);
              }}
            >
              {confirmRemove ? t('usage.limitForm.removeConfirm') : t('usage.limitForm.remove')}
            </Button>
          )}
          <HStack>
            <Button variant="ghost" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" colorScheme="brand" isLoading={creation.isLoading || updating.isLoading}>
              {t('usage.limitForm.save')}
            </Button>
          </HStack>
        </Flex>
      </ModalFooter>
    </form>
  );
}

/** What the dialog edits: an existing limit, or a new one (on a given object, or chosen in the form). */
export type LimitEditing = { limit: UsageLimit; name: string } | { target?: LimitTarget };

/** "Spending limit": a monthly amount that notifies or stops new requests (ADR-031 §9, `providers.manage`). */
export function LimitDialog({
  editing,
  limits,
  onClose,
}: {
  editing: LimitEditing | null;
  limits: UsageLimit[];
  onClose: () => void;
}) {
  const { t } = useI18n();
  const limit = editing !== null && 'limit' in editing ? editing.limit : undefined;
  const target =
    editing === null
      ? undefined
      : 'limit' in editing
        ? { scope: editing.limit.scope, scopeId: editing.limit.scope_id, name: editing.name }
        : editing.target;
  return (
    <Modal isOpen={editing !== null} onClose={onClose} size="lg" scrollBehavior="inside">
      <ModalOverlay />
      <ModalContent>
        <ModalHeader>{t('usage.limitForm.title')}</ModalHeader>
        <ModalCloseButton />
        {editing !== null && <LimitForm limit={limit} target={target} limits={limits} onClose={onClose} />}
      </ModalContent>
    </Modal>
  );
}

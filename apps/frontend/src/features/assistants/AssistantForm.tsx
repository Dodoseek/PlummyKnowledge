import {
  Alert,
  AlertDescription,
  AlertIcon,
  Box,
  Button,
  Checkbox,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  Input,
  SimpleGrid,
  Stack,
  Text,
  Textarea,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { useListEmbeddingProfilesQuery } from '../providers/providersApi';
import {
  modelLabel,
  useListAllKnowledgeBasesQuery,
  useListChatModelsQuery,
  type Assistant,
  type AssistantBody,
  type AssistantLimits,
  type AssistantRetrieval,
  type AssistantStatus,
} from './assistantsApi';
import { SetupHints } from './SetupHints';
import { useSetupStatus } from './setupStatus';
import { Select } from '../../shared/components/Select';

type NumberFields = Record<keyof AssistantRetrieval | keyof AssistantLimits, string>;

const RETRIEVAL_FIELDS: { name: keyof AssistantRetrieval; label: MessageKey; step?: string }[] = [
  { name: 'top_k', label: 'assistantForm.top_k' },
  { name: 'vector_top_k', label: 'assistantForm.vector_top_k' },
  { name: 'keyword_top_k', label: 'assistantForm.keyword_top_k' },
  { name: 'rrf_k', label: 'assistantForm.rrf_k' },
  { name: 'vector_weight', label: 'assistantForm.vector_weight', step: '0.05' },
  { name: 'keyword_weight', label: 'assistantForm.keyword_weight', step: '0.05' },
];

/** Below this, a reasoning model may spend the whole answer limit thinking and write nothing. */
const REASONING_OUTPUT_TOKENS = 4000;

/**
 * Models that reason before they answer, by their usual names (GPT-5, o-series, Qwen3, DeepSeek-R1). A hint
 * only: the name says nothing certain, and the backend reports `output_limit_reached` when it happens.
 */
function isReasoningModel(modelId: string): boolean {
  return /^(gpt-5|o\d|qwen3|deepseek-r1)/i.test(modelId.replace(/^.*\//, ''));
}

function tightReasoningLimit(modelId: string | undefined, tokens: number): boolean {
  return (
    modelId !== undefined &&
    isReasoningModel(modelId) &&
    Number.isFinite(tokens) &&
    tokens > 0 &&
    tokens < REASONING_OUTPUT_TOKENS
  );
}

const LIMIT_FIELDS: { name: keyof AssistantLimits; label: MessageKey }[] = [
  { name: 'max_context_tokens', label: 'assistantForm.max_context_tokens' },
  { name: 'max_history_messages', label: 'assistantForm.max_history_messages' },
  { name: 'max_output_tokens', label: 'assistantForm.max_output_tokens' },
];

function numbersOf(assistant: Assistant | undefined): NumberFields | null {
  if (assistant === undefined) return null;
  const values = { ...assistant.retrieval, ...assistant.limits };
  return Object.fromEntries(
    Object.entries(values).map(([key, value]) => [key, String(value)]),
  ) as NumberFields;
}

interface Props {
  /** Absent: a new assistant (retrieval and limits keep the server's defaults until it is edited). */
  assistant?: Assistant;
  submitLabel: string;
  isLoading: boolean;
  error: Parameters<typeof toApiError>[0];
  onSubmit: (body: AssistantBody) => void;
}

/** One form for creating and editing. Every rule is checked again by the backend (API_CONTRACTS.md §2.12). */
export function AssistantForm({ assistant, submitLabel, isLoading, error, onSubmit }: Props) {
  const { t, lookup } = useI18n();
  const models = useListChatModelsQuery();
  const profiles = useListEmbeddingProfilesQuery({});
  const knowledgeBases = useListAllKnowledgeBasesQuery();
  const setup = useSetupStatus();
  const [name, setName] = useState(assistant?.name ?? '');
  const [description, setDescription] = useState(assistant?.description ?? '');
  const [instructions, setInstructions] = useState(assistant?.instructions ?? '');
  const [modelId, setModelId] = useState(assistant?.model_config_id ?? '');
  const [profileId, setProfileId] = useState(assistant?.embedding_profile_id ?? '');
  const [kbIds, setKbIds] = useState<string[]>(assistant?.knowledge_base_ids ?? []);
  const [extraIds, setExtraIds] = useState<string[]>(assistant?.extra_model_config_ids ?? []);
  const [status, setStatus] = useState<AssistantStatus>(assistant?.status ?? 'active');
  const [numbers, setNumbers] = useState<NumberFields | null>(numbersOf(assistant));
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const otherError = apiError !== undefined && Object.keys(fields).length === 0 ? apiError : undefined;

  if (models.isLoading || profiles.isLoading || knowledgeBases.isLoading) return <PageSpinner />;
  const loadError = models.error ?? profiles.error ?? knowledgeBases.error;
  if (loadError !== undefined) {
    return <ApiErrorAlert error={toApiError(loadError)} title={t('assistantForm.loadFailed')} />;
  }

  // Disabled models and inactive profiles are offered only when the assistant already uses them.
  const modelOptions = (models.data ?? []).filter(
    (option) =>
      (option.model.enabled && option.provider.enabled) || option.model.id === assistant?.model_config_id,
  );
  const profileOptions = (profiles.data?.items ?? []).filter(
    (profile) => profile.status === 'active' || profile.id === assistant?.embedding_profile_id,
  );
  const selectedModel = modelId !== '' ? modelId : (modelOptions[0]?.model.id ?? '');
  // Other models to choose in the chat (ADR-038): enabled ones, and disabled ones already chosen.
  const extraOptions = (models.data ?? []).filter(
    (option) =>
      option.model.id !== selectedModel &&
      ((option.model.enabled && option.provider.enabled) || extraIds.includes(option.model.id)),
  );
  const extras = extraIds.filter((id) => extraOptions.some((option) => option.model.id === id));
  const selectedProfile = profileId !== '' ? profileId : (profileOptions[0]?.id ?? '');
  // Every knowledge base of an assistant uses its embedding profile.
  const kbOptions = (knowledgeBases.data ?? []).filter((kb) => kb.embedding_profile_id === selectedProfile);
  const hidden = kbIds.filter((id) => !kbOptions.some((kb) => kb.id === id));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = description.trim();
    const body: AssistantBody = {
      name: name.trim(),
      description: trimmed === '' ? null : trimmed,
      instructions,
      model_config_id: selectedModel,
      embedding_profile_id: selectedProfile,
      knowledge_base_ids: kbIds.filter((id) => !hidden.includes(id)),
      extra_model_config_ids: extras,
      status,
    };
    if (numbers !== null) {
      const value = (key: keyof NumberFields) => Number(numbers[key]);
      body.retrieval = Object.fromEntries(RETRIEVAL_FIELDS.map(({ name: key }) => [key, value(key)]));
      body.limits = Object.fromEntries(LIMIT_FIELDS.map(({ name: key }) => [key, value(key)]));
    }
    onSubmit(body);
  };

  if (modelOptions.length === 0 || profileOptions.length === 0) {
    return (
      <Stack spacing={3}>
        <Text color="fg.muted">{t('assistantForm.needsModels')}</Text>
        <SetupHints
          status={{
            ...setup,
            missingChat: modelOptions.length === 0,
            missingSearch: profileOptions.length === 0,
          }}
        />
      </Stack>
    );
  }

  const numberInput = (key: keyof NumberFields, label: MessageKey, step = '1') => (
    <FormControl key={key} isInvalid={fields[key] !== undefined}>
      <FormLabel fontSize="sm">{t(label)}</FormLabel>
      <Input
        type="number"
        step={step}
        value={numbers?.[key] ?? ''}
        onChange={(event) => {
          if (numbers !== null) setNumbers({ ...numbers, [key]: event.target.value });
        }}
      />
      <FormErrorMessage>{fields[key]}</FormErrorMessage>
    </FormControl>
  );

  return (
    <form onSubmit={submit} noValidate>
      <Stack spacing={4}>
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          <FormControl isRequired isInvalid={fields.name !== undefined}>
            <FormLabel>{t('common.name')}</FormLabel>
            <Input
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
            <FormErrorMessage>{fields.name}</FormErrorMessage>
          </FormControl>
          <FormControl isInvalid={fields.status !== undefined}>
            <FormLabel>{t('common.status')}</FormLabel>
            <Select
              value={status}
              onChange={setStatus}
              options={[
                { value: 'active', label: t('assistantStatus.active') },
                { value: 'disabled', label: t('assistantForm.statusDisabled') },
              ]}
            />
          </FormControl>
        </SimpleGrid>
        <FormControl isInvalid={fields.description !== undefined}>
          <FormLabel>{t('common.description')}</FormLabel>
          <Input
            value={description}
            onChange={(event) => {
              setDescription(event.target.value);
            }}
          />
          <FormErrorMessage>{fields.description}</FormErrorMessage>
        </FormControl>
        <FormControl isInvalid={fields.instructions !== undefined}>
          <FormLabel>{t('assistantForm.instructions')}</FormLabel>
          <Textarea
            rows={6}
            value={instructions}
            onChange={(event) => {
              setInstructions(event.target.value);
            }}
          />
          <FormErrorMessage>{fields.instructions}</FormErrorMessage>
          <FormHelperText>{t('assistantForm.instructionsHint')}</FormHelperText>
        </FormControl>
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          <FormControl isRequired isInvalid={fields.model_config_id !== undefined}>
            <FormLabel>{t('assistantForm.chatModel')}</FormLabel>
            <Select
              value={selectedModel}
              onChange={setModelId}
              options={modelOptions.map((option) => ({
                value: option.model.id,
                label: modelLabel(option, t),
              }))}
            />
            <FormErrorMessage>{fields.model_config_id}</FormErrorMessage>
          </FormControl>
          <FormControl isRequired isInvalid={fields.embedding_profile_id !== undefined}>
            <FormLabel>{t('assistantForm.embeddingProfile')}</FormLabel>
            <Select
              value={selectedProfile}
              onChange={setProfileId}
              options={profileOptions.map((profile) => ({
                value: profile.id,
                label: `${profile.name} (${profile.model_id})${
                  profile.status !== 'active' ? ` — ${t(`profileStatus.${profile.status}`)}` : ''
                }`,
              }))}
            />
            <FormErrorMessage>{fields.embedding_profile_id}</FormErrorMessage>
          </FormControl>
        </SimpleGrid>
        <Box as="fieldset">
          <Text as="legend" fontWeight="medium" mb={2}>
            {t('assistantForm.extraModels')}
          </Text>
          {extraOptions.length === 0 ? (
            <Text fontSize="sm" color="fg.subtle">
              {t('assistantForm.extraModelsNone')}
            </Text>
          ) : (
            <Stack spacing={1} data-testid="assistant-extra-models">
              {extraOptions.map((option) => (
                <Checkbox
                  key={option.model.id}
                  isChecked={extras.includes(option.model.id)}
                  onChange={(event) => {
                    setExtraIds(
                      event.target.checked
                        ? [...extraIds, option.model.id]
                        : extraIds.filter((id) => id !== option.model.id),
                    );
                  }}
                >
                  {modelLabel(option, t)}
                </Checkbox>
              ))}
            </Stack>
          )}
          {fields.extra_model_config_ids !== undefined && (
            <Text fontSize="sm" color="status.danger" mt={2} role="alert">
              {fields.extra_model_config_ids}
            </Text>
          )}
          <Text fontSize="sm" color="fg.subtle" mt={2}>
            {t('assistantForm.extraModelsHelp')}
          </Text>
        </Box>
        {/* A group of checkboxes: a fieldset, not one form control (each checkbox keeps its own id). */}
        <Box as="fieldset">
          <Text as="legend" fontWeight="medium" mb={2}>
            {t('assistants.knowledgeBases')}
          </Text>
          {kbOptions.length === 0 ? (
            <Text fontSize="sm" color="fg.subtle">
              {t('assistantForm.noKb')}
            </Text>
          ) : (
            <Stack spacing={1} data-testid="assistant-knowledge-bases">
              {kbOptions.map((kb) => (
                <Checkbox
                  key={kb.id}
                  isChecked={kbIds.includes(kb.id)}
                  onChange={(event) => {
                    setKbIds(event.target.checked ? [...kbIds, kb.id] : kbIds.filter((id) => id !== kb.id));
                  }}
                >
                  {kb.name}
                </Checkbox>
              ))}
            </Stack>
          )}
          {fields.knowledge_base_ids !== undefined && (
            <Text fontSize="sm" color="status.danger" mt={2} role="alert">
              {fields.knowledge_base_ids}
            </Text>
          )}
          <Text fontSize="sm" color="fg.subtle" mt={2}>
            {t('assistantForm.kbHint')}
            {hidden.length > 0 && ` ${t('assistantForm.kbRemoved')}`}
          </Text>
        </Box>
        {numbers !== null && (
          <>
            <Heading size="sm">{t('assistantForm.retrieval')}</Heading>
            <SimpleGrid columns={{ base: 1, md: 3 }} spacing={4}>
              {RETRIEVAL_FIELDS.map(({ name: key, label, step }) => numberInput(key, label, step))}
            </SimpleGrid>
            <Heading size="sm">{t('assistantForm.limits')}</Heading>
            <SimpleGrid columns={{ base: 1, md: 3 }} spacing={4}>
              {LIMIT_FIELDS.map(({ name: key, label }) => numberInput(key, label))}
            </SimpleGrid>
            <Text fontSize="sm" color="fg.subtle">
              {t('assistantForm.outputTokensHint')}
            </Text>
            {tightReasoningLimit(
              modelOptions.find((option) => option.model.id === selectedModel)?.model.model_id,
              Number(numbers.max_output_tokens),
            ) && (
              <Alert status="warning" borderRadius="md" data-testid="output-limit-warning">
                <AlertIcon />
                <AlertDescription>
                  {t('assistantForm.outputTokensLow', { tokens: REASONING_OUTPUT_TOKENS })}
                </AlertDescription>
              </Alert>
            )}
          </>
        )}
        {otherError !== undefined && <ApiErrorAlert error={otherError} title={t('common.notSaved')} />}
        <Button
          type="submit"
          colorScheme="brand"
          alignSelf="flex-start"
          isLoading={isLoading}
          isDisabled={name.trim() === ''}
        >
          {submitLabel}
        </Button>
      </Stack>
    </form>
  );
}

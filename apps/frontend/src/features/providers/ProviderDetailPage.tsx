import {
  Flex,
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Code,
  FormControl,
  FormErrorMessage,
  FormLabel,
  Heading,
  HStack,
  Input,
  Link,
  NumberInput,
  NumberInputField,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
  useToast,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink, useLocation, useNavigate, useParams } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorMessage, fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { ConfirmButton } from '../admin/components';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { chatPresetsFor } from './chatPresets';
import { EnabledBadge, KeySummary, LastTestBadge, TestOutcome } from './components';
import { PRESET_TIERS } from './embeddingPresets';
import { StandardChatModelNotice, StandardProfileNotice } from './StandardProfileNotice';
import type { StandardProfileState } from './standardProfile';
import {
  LOCAL_PROVIDER_TYPE,
  PROVIDER_TYPES,
  providerTypeLabel,
  useCreateModelMutation,
  useDeleteModelMutation,
  useDeleteProviderMutation,
  useGetProviderQuery,
  useListModelsQuery,
  useTestProviderMutation,
  useUpdateModelMutation,
  useUpdateProviderMutation,
  type ConnectionTestResult,
  type Provider,
} from './providersApi';

function DetailsCard({ provider, canManage }: { provider: Provider; canManage: boolean }) {
  const { t, lookup } = useI18n();
  const toast = useToast();
  const [updateProvider, { isLoading, error }] = useUpdateProviderMutation();
  const [name, setName] = useState(provider.name);
  const [baseUrl, setBaseUrl] = useState(provider.base_url);
  const [timeout, setTimeoutSeconds] = useState(String(provider.settings.timeout_seconds));
  const isLocal = provider.provider_type === LOCAL_PROVIDER_TYPE; // its address is the server's configuration
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);

  const onSave = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await updateProvider({
        id: provider.id,
        name: name.trim(),
        ...(isLocal ? {} : { base_url: baseUrl.trim() }),
        settings: { timeout_seconds: Number(timeout) },
      }).unwrap();
      toast({ status: 'success', title: t('provider.saved') });
    } catch {
      // Shown below.
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('provider.settings')}</Heading>
      </CardHeader>
      <CardBody>
        <form onSubmit={(event) => void onSave(event)} noValidate>
          <Stack spacing={4}>
            <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
              <FormControl isInvalid={fields.name !== undefined} isReadOnly={!canManage}>
                <FormLabel>{t('common.name')}</FormLabel>
                <Input
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                  }}
                />
                <FormErrorMessage>{fields.name}</FormErrorMessage>
              </FormControl>
              <FormControl isInvalid={fields.timeout_seconds !== undefined} isReadOnly={!canManage}>
                <FormLabel>{t('provider.timeout')}</FormLabel>
                <NumberInput
                  min={1}
                  max={600}
                  value={timeout}
                  onChange={(value) => {
                    setTimeoutSeconds(value);
                  }}
                >
                  <NumberInputField />
                </NumberInput>
                <FormErrorMessage>{fields.timeout_seconds}</FormErrorMessage>
              </FormControl>
              <FormControl
                isInvalid={fields.base_url !== undefined}
                isReadOnly={!canManage}
                gridColumn="1 / -1"
                hidden={isLocal}
              >
                <FormLabel>{t('providers.baseUrl')}</FormLabel>
                <Input
                  value={baseUrl}
                  onChange={(event) => {
                    setBaseUrl(event.target.value);
                  }}
                />
                <FormErrorMessage>
                  {apiError?.code === 'endpoint_not_allowed' ? messageFor(apiError, lookup) : fields.base_url}
                </FormErrorMessage>
              </FormControl>
            </SimpleGrid>
            {apiError !== undefined && Object.keys(fields).length === 0 && (
              <ApiErrorAlert error={apiError} title={t('common.notSaved')} />
            )}
            {canManage && (
              <HStack>
                <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                  {t('common.save')}
                </Button>
                <Switch
                  isChecked={provider.enabled}
                  onChange={(event) => {
                    void updateProvider({ id: provider.id, enabled: event.target.checked });
                  }}
                >
                  {t('provider.enabledSwitch')}
                </Switch>
              </HStack>
            )}
          </Stack>
        </form>
      </CardBody>
    </Card>
  );
}

function KeyCard({ provider }: { provider: Provider }) {
  const { t, lookup } = useI18n();
  const toast = useToast();
  const [updateProvider, { isLoading, reset }] = useUpdateProviderMutation();
  // Write-only: kept in this component only and cleared after saving.
  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState<ApiError>();
  const keyRequired = PROVIDER_TYPES.find((item) => item.value === provider.provider_type)?.keyRequired;

  const save = async (value: string | null) => {
    setError(undefined);
    try {
      await updateProvider({ id: provider.id, api_key: value }).unwrap();
      setApiKey('');
      toast({
        status: 'success',
        title: value === null ? t('provider.keyRemoved') : t('provider.keyReplaced'),
      });
    } catch (caught) {
      setError(toApiError(caught as Parameters<typeof toApiError>[0]));
    } finally {
      reset(); // the request carried the key: drop it from the RTK Query cache
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('providers.apiKey')}</Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          <HStack>
            <Text>{t('provider.currentKey')}</Text>
            <KeySummary provider={provider} />
          </HStack>
          <form
            autoComplete="off"
            onSubmit={(event) => {
              event.preventDefault();
              if (apiKey !== '') void save(apiKey);
            }}
          >
            <HStack align="flex-start">
              <FormControl isInvalid={(error?.fieldErrors ?? []).length > 0}>
                <Input
                  type="password"
                  aria-label={t('provider.newKey')}
                  placeholder={provider.has_secret ? t('provider.newKeyReplace') : t('provider.enterKey')}
                  autoComplete="off"
                  spellCheck={false}
                  value={apiKey}
                  onChange={(event) => {
                    setApiKey(event.target.value);
                  }}
                />
                <FormErrorMessage>
                  {error?.fieldErrors?.[0] !== undefined && fieldErrorMessage(error.fieldErrors[0], lookup)}
                </FormErrorMessage>
              </FormControl>
              <Button type="submit" isLoading={isLoading} isDisabled={apiKey === ''} flexShrink={0}>
                {provider.has_secret ? t('provider.replaceKey') : t('provider.setKey')}
              </Button>
            </HStack>
          </form>
          {provider.has_secret && !keyRequired && (
            <ConfirmButton
              label={t('provider.removeKey')}
              confirmLabel={t('provider.removeKeyConfirm')}
              onConfirm={() => void save(null)}
              isLoading={isLoading}
            />
          )}
          {error !== undefined && (error.fieldErrors ?? []).length === 0 && (
            <ApiErrorAlert error={error} title={t('provider.keyNotChanged')} />
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

function ConnectionCard({
  provider,
  canManage,
  onResult,
}: {
  provider: Provider;
  canManage: boolean;
  onResult: (result: ConnectionTestResult) => void;
}) {
  const { t, formatDateTime } = useI18n();
  const [testProvider, { data, isLoading, error }] = useTestProviderMutation();
  const apiError = error === undefined ? undefined : toApiError(error);

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('provider.connection')}</Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          <HStack>
            <Text>{t('provider.lastTest')}</Text>
            <LastTestBadge lastTest={provider.last_test} />
            {provider.last_test !== null && (
              <Text color="fg.subtle" fontSize="sm">
                {formatDateTime(provider.last_test.tested_at)}
                {provider.last_test.error_code !== null && ` · ${provider.last_test.error_code}`}
              </Text>
            )}
          </HStack>
          {canManage && (
            <Button
              alignSelf="flex-start"
              isLoading={isLoading}
              onClick={() => {
                void testProvider(provider.id)
                  .unwrap()
                  .then(onResult)
                  .catch(() => undefined);
              }}
            >
              {t('provider.test')}
            </Button>
          )}
          {data !== undefined && (
            <TestOutcome
              ok={data.status === 'ok'}
              title={
                data.status === 'ok'
                  ? t('provider.connectedIn', { ms: data.latency_ms })
                  : t('provider.connectionFailed')
              }
              details={
                data.status === 'ok'
                  ? t('provider.modelsAvailable', { count: data.models.length })
                  : undefined
              }
              error={data.error}
            />
          )}
          {apiError !== undefined && <ApiErrorAlert error={apiError} title={t('provider.testNotRun')} />}
        </Stack>
      </CardBody>
    </Card>
  );
}

function ModelsCard({
  provider,
  canManage,
  suggestions,
}: {
  provider: Provider;
  canManage: boolean;
  suggestions: string[];
}) {
  const { t, lookup } = useI18n();
  const models = useListModelsQuery(provider.id);
  const [createModel, createState] = useCreateModelMutation();
  const [updateModel] = useUpdateModelMutation();
  const [deleteModel] = useDeleteModelMutation();
  const [modelId, setModelId] = useState('');
  const [displayName, setDisplayName] = useState('');
  const recommended = chatPresetsFor(provider.provider_type);
  const createError = createState.error === undefined ? undefined : toApiError(createState.error);
  const fields = fieldErrorsByName(createError, lookup);

  const onAdd = async (event: FormEvent) => {
    event.preventDefault();
    if (modelId.trim() === '') return;
    try {
      await createModel({
        providerId: provider.id,
        model_id: modelId.trim(),
        display_name: displayName.trim() === '' ? null : displayName.trim(),
      }).unwrap();
      setModelId('');
      setDisplayName('');
    } catch {
      // Shown below.
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('provider.chatModels')}</Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          {models.isLoading && <PageSpinner />}
          {models.isError && (
            <ApiErrorAlert error={toApiError(models.error)} title={t('provider.modelsFailed')} />
          )}
          {models.data?.items.length === 0 && <Text color="fg.subtle">{t('provider.noModels')}</Text>}
          {models.data !== undefined && models.data.items.length > 0 && (
            <TableContainer>
              <Table size="sm">
                <Thead>
                  <Tr>
                    <Th>{t('provider.modelId')}</Th>
                    <Th>{t('provider.displayName')}</Th>
                    <Th>{t('provider.enabledSwitch')}</Th>
                    {canManage && <Th />}
                  </Tr>
                </Thead>
                <Tbody>
                  {models.data.items.map((model) => (
                    <Tr key={model.id}>
                      <Td fontFamily="mono">{model.model_id}</Td>
                      <Td>{model.display_name ?? '—'}</Td>
                      <Td>
                        <Switch
                          aria-label={t('provider.enableModel', { model: model.model_id })}
                          isChecked={model.enabled}
                          isDisabled={!canManage}
                          onChange={(event) => {
                            void updateModel({
                              providerId: provider.id,
                              id: model.id,
                              enabled: event.target.checked,
                            });
                          }}
                        />
                      </Td>
                      {canManage && (
                        <Td>
                          <ConfirmButton
                            label={t('common.remove')}
                            confirmLabel={t('provider.removeModel')}
                            onConfirm={() => void deleteModel({ providerId: provider.id, id: model.id })}
                          />
                        </Td>
                      )}
                    </Tr>
                  ))}
                </Tbody>
              </Table>
            </TableContainer>
          )}
          {canManage && recommended !== undefined && models.data !== undefined && (
            <Stack spacing={2} data-testid="recommended-models">
              <Heading size="sm">{t('provider.recommended')}</Heading>
              {PRESET_TIERS.map((tier) => {
                const preset = recommended[tier];
                const added = (models.data?.items ?? []).some((model) => model.model_id === preset.modelId);
                const listed = suggestions.length === 0 ? undefined : suggestions.includes(preset.modelId);
                return (
                  <HStack
                    key={tier}
                    align="flex-start"
                    justify="space-between"
                    borderWidth="1px"
                    borderRadius="md"
                    p={3}
                    data-testid={`recommended-${tier}`}
                  >
                    <Stack spacing={0}>
                      <HStack spacing={2} wrap="wrap">
                        <Text fontWeight="semibold">{preset.displayName}</Text>
                        <Badge>{t(`presetTier.${tier}`)}</Badge>
                        {listed === false && (
                          <Badge colorScheme="orange">
                            {provider.provider_type === 'ollama'
                              ? t('provider.recommendedNotPulled')
                              : t('provider.recommendedNotListed')}
                          </Badge>
                        )}
                      </HStack>
                      <Text fontSize="sm" color="fg.muted">
                        {t(preset.note)}
                      </Text>
                      {listed === false && provider.provider_type === 'ollama' && (
                        <Code fontSize="xs" alignSelf="flex-start" mt={1}>
                          ollama pull {preset.modelId}
                        </Code>
                      )}
                    </Stack>
                    <Button
                      size="sm"
                      flexShrink={0}
                      isDisabled={added}
                      isLoading={
                        createState.isLoading && createState.originalArgs?.model_id === preset.modelId
                      }
                      aria-label={t('provider.addRecommended', { model: preset.displayName })}
                      onClick={() => {
                        void createModel({
                          providerId: provider.id,
                          model_id: preset.modelId,
                          display_name: preset.displayName,
                        });
                      }}
                    >
                      {added ? t('provider.recommendedAdded') : t('provider.addModel')}
                    </Button>
                  </HStack>
                );
              })}
              <Heading size="sm" pt={2}>
                {t('provider.otherModel')}
              </Heading>
            </Stack>
          )}
          {canManage && (
            <form onSubmit={(event) => void onAdd(event)} noValidate>
              <Stack spacing={2}>
                <HStack align="flex-start">
                  <FormControl isInvalid={fields.model_id !== undefined}>
                    <Input
                      aria-label={t('provider.modelId')}
                      placeholder={t('provider.modelId')}
                      list="provider-model-suggestions"
                      value={modelId}
                      onChange={(event) => {
                        setModelId(event.target.value);
                      }}
                    />
                    <FormErrorMessage>{fields.model_id}</FormErrorMessage>
                  </FormControl>
                  <Input
                    aria-label={t('provider.displayName')}
                    placeholder={t('provider.displayNameOptional')}
                    value={displayName}
                    onChange={(event) => {
                      setDisplayName(event.target.value);
                    }}
                  />
                  <Button type="submit" colorScheme="brand" isLoading={createState.isLoading} flexShrink={0}>
                    {t('provider.addModel')}
                  </Button>
                </HStack>
                <datalist id="provider-model-suggestions">
                  {suggestions.map((id) => (
                    <option key={id} value={id} />
                  ))}
                </datalist>
                {createError !== undefined && Object.keys(fields).length === 0 && (
                  <ApiErrorAlert error={createError} title={t('provider.modelNotAdded')} />
                )}
              </Stack>
            </form>
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

function ProviderDetail({ providerId }: { providerId: string }) {
  const { t, lookup } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const setUp = location.state as StandardProfileState | null;
  const standardProfile = setUp?.standardProfile;
  const standardChatModel = setUp?.standardChatModel;
  const canManage = useHasPermission(PERMISSIONS.providersManage);
  const provider = useGetProviderQuery(providerId);
  const [deleteProvider, deleteState] = useDeleteProviderMutation();
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const deleteError = deleteState.error === undefined ? undefined : toApiError(deleteState.error);

  if (provider.isLoading) return <PageSpinner />;
  if (provider.isError || provider.data === undefined) {
    return <ApiErrorAlert error={toApiError(provider.error)} title={t('provider.loadFailed')} />;
  }
  const data = provider.data;

  return (
    <Stack spacing={6}>
      <Flex
        direction={{ base: 'column', md: 'row' }}
        justify="space-between"
        align={{ base: 'stretch', md: 'flex-start' }}
        gap={4}
      >
        <Stack spacing={1}>
          <Heading as="h1" size="lg">
            {data.name}
          </Heading>
          <HStack>
            <Text color="fg.subtle">{providerTypeLabel(data.provider_type, lookup)}</Text>
            <EnabledBadge enabled={data.enabled} />
          </HStack>
        </Stack>
        {canManage && (
          <ConfirmButton
            label={t('provider.delete')}
            confirmLabel={t('provider.delete')}
            isLoading={deleteState.isLoading}
            onConfirm={() => {
              void deleteProvider(data.id)
                .unwrap()
                .then(() => navigate('/admin/providers'))
                .catch(() => undefined);
            }}
          />
        )}
      </Flex>
      {deleteError !== undefined && <ApiErrorAlert error={deleteError} title={t('common.notDeleted')} />}
      {standardChatModel !== undefined && <StandardChatModelNotice outcome={standardChatModel} />}
      {standardProfile !== undefined && <StandardProfileNotice outcome={standardProfile} />}
      <DetailsCard key={data.updated_at} provider={data} canManage={canManage} />
      {data.provider_type === LOCAL_PROVIDER_TYPE && (
        <Link as={RouterLink} to="/admin/embedding-providers" color="fg.accent">
          {t('admin.section.embeddingProviders.title')}
        </Link>
      )}
      {canManage && data.provider_type !== LOCAL_PROVIDER_TYPE && <KeyCard provider={data} />}
      <ConnectionCard
        provider={data}
        canManage={canManage}
        onResult={(result) => {
          setSuggestions(result.models);
        }}
      />
      {data.provider_type !== LOCAL_PROVIDER_TYPE && (
        <ModelsCard provider={data} canManage={canManage} suggestions={suggestions} />
      )}
    </Stack>
  );
}

export function ProviderDetailPage() {
  const { providerId } = useParams();
  return (
    <RequirePermission permission={PERMISSIONS.providersRead}>
      {providerId !== undefined && <ProviderDetail providerId={providerId} />}
    </RequirePermission>
  );
}

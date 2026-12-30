import {
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  NumberInput,
  NumberInputField,
  Radio,
  RadioGroup,
  SimpleGrid,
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
import { useState, type FormEvent } from 'react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { ConfirmButton, Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { PRESET_TIERS, presetsFor, type PresetTier } from './embeddingPresets';
import { TestOutcome } from './components';
import {
  EMBEDDING_PROVIDER_TYPES,
  useCreateEmbeddingProfileMutation,
  useDeleteProfileVectorsMutation,
  useLazyGetProfileVectorsQuery,
  useListEmbeddingProfilesQuery,
  useListProvidersQuery,
  useTestEmbeddingProfileMutation,
  useUpdateEmbeddingProfileMutation,
  type DistanceMetric,
  type EmbeddingProfile,
  type Provider,
  type ProfileStatus,
} from './providersApi';
import { Select } from '../../shared/components/Select';

const METRICS: { value: DistanceMetric; label: MessageKey }[] = [
  { value: 'cosine', label: 'metric.cosine' },
  { value: 'inner_product', label: 'metric.inner_product' },
  { value: 'l2', label: 'metric.l2' },
];

const STATUSES: ProfileStatus[] = ['active', 'deprecated', 'retired'];

function CreateProfileForm({ providers }: { providers: Provider[] }) {
  const { t, lookup } = useI18n();
  const [createProfile, { isLoading, error }] = useCreateEmbeddingProfileMutation();
  const candidates = providers.filter((provider) =>
    EMBEDDING_PROVIDER_TYPES.includes(provider.provider_type),
  );
  const [name, setName] = useState('');
  const [providerId, setProviderId] = useState('');
  // A tier fills the model fields from a preset; editing any of them switches to custom settings.
  const [choice, setChoice] = useState<PresetTier | 'custom'>('balanced');
  const [modelId, setModelId] = useState('');
  const [dimensions, setDimensions] = useState('');
  const [metric, setMetric] = useState<DistanceMetric>('cosine');
  const [normalize, setNormalize] = useState(false);
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const selectedProvider = providerId !== '' ? providerId : (candidates[0]?.id ?? '');
  const provider = candidates.find((candidate) => candidate.id === selectedProvider);
  const presets = presetsFor(provider?.provider_type);
  const preset = presets !== undefined && choice !== 'custom' ? presets[choice] : undefined;
  const effective = {
    modelId: preset?.modelId ?? modelId.trim(),
    dimensions: preset?.dimensions ?? Number(dimensions),
    metric: preset?.metric ?? metric,
    normalize: preset?.normalize ?? normalize,
  };
  const suggestedName =
    provider !== undefined && effective.modelId !== '' ? `${provider.name} · ${effective.modelId}` : '';
  const toCustom = () => {
    if (preset !== undefined) {
      setModelId(preset.modelId);
      setDimensions(String(preset.dimensions));
      setMetric(preset.metric);
      setNormalize(preset.normalize);
    }
    setChoice('custom');
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await createProfile({
        name: name.trim() !== '' ? name.trim() : suggestedName,
        provider_id: selectedProvider,
        model_id: effective.modelId,
        dimensions: effective.dimensions,
        distance_metric: effective.metric,
        normalize: effective.normalize,
      }).unwrap();
      setName('');
      setModelId('');
      setDimensions('');
      setChoice('balanced');
    } catch {
      // Shown below.
    }
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('profiles.add')}</Heading>
      </CardHeader>
      <CardBody>
        {candidates.length === 0 ? (
          <Text color="fg.subtle">{t('profiles.needProvider')}</Text>
        ) : (
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
            <Stack spacing={4}>
              <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
                <FormControl isRequired={suggestedName === ''} isInvalid={fields.name !== undefined}>
                  <FormLabel>{t('common.name')}</FormLabel>
                  <Input
                    value={name}
                    placeholder={suggestedName}
                    onChange={(event) => {
                      setName(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{fields.name}</FormErrorMessage>
                </FormControl>
                <FormControl isRequired isInvalid={fields.provider_id !== undefined}>
                  <FormLabel>{t('sources.provider')}</FormLabel>
                  <Select
                    value={selectedProvider}
                    onChange={setProviderId}
                    options={candidates.map((provider) => ({ value: provider.id, label: provider.name }))}
                  />
                  <FormErrorMessage>{fields.provider_id}</FormErrorMessage>
                </FormControl>
              </SimpleGrid>
              {presets === undefined ? (
                <Text fontSize="sm" color="fg.subtle">
                  {t('profiles.noPresets')}
                </Text>
              ) : (
                <FormControl as="fieldset">
                  <FormLabel as="legend">{t('profiles.choice')}</FormLabel>
                  <RadioGroup
                    value={choice}
                    onChange={(value) => {
                      if (value === 'custom') toCustom();
                      else setChoice(value as PresetTier);
                    }}
                  >
                    <HStack spacing={6} flexWrap="wrap">
                      {PRESET_TIERS.map((tier) => (
                        <Radio key={tier} value={tier}>
                          {t(`presetTier.${tier}`)}
                        </Radio>
                      ))}
                      <Radio value="custom">{t('profiles.custom')}</Radio>
                    </HStack>
                  </RadioGroup>
                  {preset !== undefined && (
                    <Stack spacing={1} mt={2} data-testid="preset-summary">
                      <Text fontSize="sm">
                        {t('profiles.presetSummary', {
                          model: preset.modelId,
                          dimensions: preset.dimensions,
                        })}
                      </Text>
                      <Text fontSize="sm" color="fg.subtle">
                        {t(preset.note)}
                      </Text>
                      {provider?.provider_type === 'ollama' && (
                        <Text fontSize="sm" color="fg.subtle">
                          {t('profiles.pullFirst', { command: `ollama pull ${preset.modelId}` })}
                        </Text>
                      )}
                    </Stack>
                  )}
                  {preset === undefined && (
                    <Text fontSize="sm" color="fg.subtle" mt={2}>
                      {t('profiles.customHint')}
                    </Text>
                  )}
                </FormControl>
              )}
              {preset === undefined && (
                <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
                  <FormControl isRequired isInvalid={fields.model_id !== undefined}>
                    <FormLabel>{t('provider.modelId')}</FormLabel>
                    <Input
                      value={modelId}
                      placeholder="text-embedding-3-small"
                      onChange={(event) => {
                        setModelId(event.target.value);
                      }}
                    />
                    <FormErrorMessage>{fields.model_id}</FormErrorMessage>
                  </FormControl>
                  <FormControl isRequired isInvalid={fields.dimensions !== undefined}>
                    <FormLabel>{t('profiles.dimensions')}</FormLabel>
                    <NumberInput
                      min={1}
                      max={4000}
                      value={dimensions}
                      onChange={(value) => {
                        setDimensions(value);
                      }}
                    >
                      <NumberInputField />
                    </NumberInput>
                    <FormErrorMessage>{fields.dimensions}</FormErrorMessage>
                    <FormHelperText>{t('profiles.dimensionsHint')}</FormHelperText>
                  </FormControl>
                  <FormControl>
                    <FormLabel>{t('profiles.metric')}</FormLabel>
                    <Select
                      value={metric}
                      onChange={setMetric}
                      options={METRICS.map((item) => ({ value: item.value, label: t(item.label) }))}
                    />
                  </FormControl>
                  <Checkbox
                    alignSelf="flex-end"
                    isChecked={normalize}
                    onChange={(event) => {
                      setNormalize(event.target.checked);
                    }}
                  >
                    {t('profiles.normalize')}
                  </Checkbox>
                </SimpleGrid>
              )}
              <Text fontSize="sm" color="fg.subtle">
                {t('profiles.immutableHint')}
              </Text>
              {apiError !== undefined && Object.keys(fields).length === 0 && (
                <ApiErrorAlert error={apiError} title={t('profiles.notAdded')} />
              )}
              <Button type="submit" colorScheme="brand" alignSelf="flex-start" isLoading={isLoading}>
                {t('profiles.addShort')}
              </Button>
            </Stack>
          </form>
        )}
      </CardBody>
    </Card>
  );
}

function ProfileRow({
  profile,
  providerName,
  canManage,
}: {
  profile: EmbeddingProfile;
  providerName: string;
  canManage: boolean;
}) {
  const { t, lookup, formatNumber } = useI18n();
  const [readVectors, vectors] = useLazyGetProfileVectorsQuery();
  const [deleteVectors, deletion] = useDeleteProfileVectorsMutation();
  const [updateProfile, updateState] = useUpdateEmbeddingProfileMutation();
  const [testProfile, testState] = useTestEmbeddingProfileMutation();
  const updateError = updateState.error === undefined ? undefined : toApiError(updateState.error);
  const testError = testState.error === undefined ? undefined : toApiError(testState.error);
  const vectorsError = vectors.error ?? deletion.error;
  const result = testState.data;
  const canDeleteVectors =
    canManage && deletion.data === undefined && vectors.data?.deletable === true && vectors.data.vectors > 0;

  return (
    <>
      <Tr>
        <Td>{profile.name}</Td>
        <Td>{providerName}</Td>
        <Td fontFamily="mono">{profile.model_id}</Td>
        <Td isNumeric>{profile.dimensions}</Td>
        <Td>{lookup(`metric.${profile.distance_metric}`) ?? profile.distance_metric}</Td>
        <Td>
          <Select
            size="sm"
            aria-label={t('profiles.statusOf', { name: profile.name })}
            value={profile.status}
            isDisabled={!canManage || profile.status === 'retired'}
            onChange={(status) => {
              void updateProfile({ id: profile.id, status });
            }}
            options={STATUSES.map((status) => ({ value: status, label: t(`profileStatus.${status}`) }))}
          />
        </Td>
        {canManage && (
          <Td>
            <HStack>
              <Button size="sm" isLoading={testState.isLoading} onClick={() => void testProfile(profile.id)}>
                {t('profiles.test')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                isLoading={vectors.isFetching}
                aria-label={`${t('profiles.vectors')}: ${profile.name}`}
                onClick={() => {
                  deletion.reset();
                  void readVectors(profile.id);
                }}
              >
                {t('profiles.vectors')}
              </Button>
            </HStack>
          </Td>
        )}
      </Tr>
      {(vectors.data !== undefined || vectorsError !== undefined) && (
        <Tr>
          <Td colSpan={canManage ? 7 : 6} whiteSpace="normal" data-testid="profile-vectors">
            <Stack spacing={2}>
              {deletion.data !== undefined ? (
                <Text>{t('installationStatus.deleting')}</Text>
              ) : (
                vectors.data !== undefined && (
                  <Text>
                    {t('profiles.vectorsInfo', {
                      vectors: formatNumber(vectors.data.vectors),
                      bases: formatNumber(vectors.data.knowledge_bases),
                    })}
                  </Text>
                )
              )}
              {canDeleteVectors && (
                <>
                  <Text fontSize="sm" color="fg.subtle">
                    {t('profiles.vectorsHint')}
                  </Text>
                  <ConfirmButton
                    label={t('profiles.deleteVectors')}
                    confirmLabel={t('common.confirmDelete')}
                    isLoading={deletion.isLoading}
                    onConfirm={() => void deleteVectors(profile.id)}
                  />
                </>
              )}
              {vectorsError !== undefined && (
                <ApiErrorAlert error={toApiError(vectorsError)} title={t('common.notDone')} />
              )}
            </Stack>
          </Td>
        </Tr>
      )}
      {(result !== undefined || testError !== undefined || updateError !== undefined) && (
        <Tr>
          <Td colSpan={canManage ? 7 : 6} whiteSpace="normal">
            {result !== undefined && (
              <TestOutcome
                ok={result.status === 'ok'}
                title={
                  result.status === 'ok'
                    ? t('profiles.testOk', { dimensions: result.actual_dimensions ?? '' })
                    : t('profiles.testFailed')
                }
                details={
                  result.actual_dimensions !== null && result.status !== 'ok'
                    ? t('profiles.dimensionsMismatch', {
                        expected: result.expected_dimensions,
                        actual: result.actual_dimensions,
                      })
                    : undefined
                }
                error={result.error}
              />
            )}
            {testError !== undefined && <ApiErrorAlert error={testError} title={t('provider.testNotRun')} />}
            {updateError !== undefined && <ApiErrorAlert error={updateError} title={t('common.notSaved')} />}
          </Td>
        </Tr>
      )}
    </>
  );
}

function ProfilesList() {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.providersManage);
  const pager = useCursorPager();
  const profiles = useListEmbeddingProfilesQuery(pager.cursor !== undefined ? { cursor: pager.cursor } : {});
  const providers = useListProvidersQuery({});
  const providerItems = providers.data?.items ?? [];
  const names = new Map(providerItems.map((provider) => [provider.id, provider.name]));

  return (
    <Stack spacing={6}>
      <Heading as="h1" size="lg">
        {t('profiles.title')}
      </Heading>
      <Card>
        <CardBody>
          {profiles.isLoading && <PageSpinner />}
          {profiles.isError && (
            <ApiErrorAlert error={toApiError(profiles.error)} title={t('profiles.loadFailed')} />
          )}
          {profiles.data !== undefined && (
            <Stack spacing={4}>
              <TableContainer>
                <Table size="sm">
                  <Thead>
                    <Tr>
                      <Th>{t('common.name')}</Th>
                      <Th>{t('sources.provider')}</Th>
                      <Th>{t('profiles.model')}</Th>
                      <Th isNumeric>{t('profiles.dimensions')}</Th>
                      <Th>{t('profiles.metricShort')}</Th>
                      <Th>{t('common.status')}</Th>
                      {canManage && <Th />}
                    </Tr>
                  </Thead>
                  <Tbody>
                    {profiles.data.items.map((profile) => (
                      <ProfileRow
                        key={profile.id}
                        profile={profile}
                        providerName={names.get(profile.provider_id) ?? '—'}
                        canManage={canManage}
                      />
                    ))}
                  </Tbody>
                </Table>
              </TableContainer>
              {profiles.data.items.length === 0 && <Text color="fg.subtle">{t('profiles.empty')}</Text>}
              <Pager pager={pager} nextCursor={profiles.data.next_cursor} />
            </Stack>
          )}
        </CardBody>
      </Card>
      {canManage && providers.data !== undefined && (
        <HStack align="stretch">
          <CreateProfileForm providers={providerItems} />
        </HStack>
      )}
    </Stack>
  );
}

export function EmbeddingProfilesPage() {
  return (
    <RequirePermission permission={PERMISSIONS.providersRead}>
      <ProfilesList />
    </RequirePermission>
  );
}

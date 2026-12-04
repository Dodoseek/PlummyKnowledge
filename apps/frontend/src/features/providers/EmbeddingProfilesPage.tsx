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
  Link,
  NumberInput,
  NumberInputField,
  Select,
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
import { Link as RouterLink } from 'react-router';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { TestOutcome } from './components';
import {
  EMBEDDING_PROVIDER_TYPES,
  useCreateEmbeddingProfileMutation,
  useListEmbeddingProfilesQuery,
  useListProvidersQuery,
  useTestEmbeddingProfileMutation,
  useUpdateEmbeddingProfileMutation,
  type DistanceMetric,
  type EmbeddingProfile,
  type Provider,
  type ProfileStatus,
} from './providersApi';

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
  const [modelId, setModelId] = useState('');
  const [dimensions, setDimensions] = useState('');
  const [metric, setMetric] = useState<DistanceMetric>('cosine');
  const [normalize, setNormalize] = useState(false);
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const selectedProvider = providerId !== '' ? providerId : (candidates[0]?.id ?? '');

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await createProfile({
        name: name.trim(),
        provider_id: selectedProvider,
        model_id: modelId.trim(),
        dimensions: Number(dimensions),
        distance_metric: metric,
        normalize,
      }).unwrap();
      setName('');
      setModelId('');
      setDimensions('');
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
          <Text color="gray.500">{t('profiles.needProvider')}</Text>
        ) : (
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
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
                <FormControl isRequired isInvalid={fields.provider_id !== undefined}>
                  <FormLabel>{t('sources.provider')}</FormLabel>
                  <Select
                    value={selectedProvider}
                    onChange={(event) => {
                      setProviderId(event.target.value);
                    }}
                  >
                    {candidates.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.name}
                      </option>
                    ))}
                  </Select>
                  <FormErrorMessage>{fields.provider_id}</FormErrorMessage>
                </FormControl>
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
                    onChange={(event) => {
                      setMetric(event.target.value as DistanceMetric);
                    }}
                  >
                    {METRICS.map((item) => (
                      <option key={item.value} value={item.value}>
                        {t(item.label)}
                      </option>
                    ))}
                  </Select>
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
              <Text fontSize="sm" color="gray.500">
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
  const { t, lookup } = useI18n();
  const [updateProfile, updateState] = useUpdateEmbeddingProfileMutation();
  const [testProfile, testState] = useTestEmbeddingProfileMutation();
  const updateError = updateState.error === undefined ? undefined : toApiError(updateState.error);
  const testError = testState.error === undefined ? undefined : toApiError(testState.error);
  const result = testState.data;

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
            onChange={(event) => {
              void updateProfile({ id: profile.id, status: event.target.value as ProfileStatus });
            }}
          >
            {STATUSES.map((status) => (
              <option key={status} value={status}>
                {t(`profileStatus.${status}`)}
              </option>
            ))}
          </Select>
        </Td>
        {canManage && (
          <Td>
            <Button size="sm" isLoading={testState.isLoading} onClick={() => void testProfile(profile.id)}>
              {t('profiles.test')}
            </Button>
          </Td>
        )}
      </Tr>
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
      <Link as={RouterLink} to="/admin/providers" color="brand.500" fontSize="sm">
        {t('provider.back')}
      </Link>
      <Heading size="lg">{t('profiles.title')}</Heading>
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
              {profiles.data.items.length === 0 && <Text color="gray.500">{t('profiles.empty')}</Text>}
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

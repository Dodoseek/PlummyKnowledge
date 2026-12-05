import {
  Flex,
  Alert,
  AlertIcon,
  Button,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  Input,
  Link,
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
import { Link as RouterLink, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { EnabledBadge, KeySummary, LastTestBadge } from './components';
import { useStandardChatModelSetup } from './standardChatModel';
import { useStandardProfileSetup, type StandardProfileState } from './standardProfile';
import {
  EMBEDDING_PROVIDER_TYPES,
  PROVIDER_TYPES,
  providerTypeLabel,
  useCreateProviderMutation,
  useListProvidersQuery,
  type CreateProviderBody,
  type ProviderType,
} from './providersApi';

function CreateProviderForm() {
  const { t, lookup } = useI18n();
  const navigate = useNavigate();
  const [createProvider, { isLoading, reset }] = useCreateProviderMutation();
  const setUpStandardChatModel = useStandardChatModelSetup();
  const setUpStandardProfile = useStandardProfileSetup();
  const [settingUp, setSettingUp] = useState(false);
  const [name, setName] = useState('');
  const [type, setType] = useState<ProviderType>('openai');
  const [baseUrl, setBaseUrl] = useState('');
  // Write-only: lives in this component only, never in the store, storage or the URL.
  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState<ApiError>();
  const fields = fieldErrorsByName(error, lookup);
  const meta = PROVIDER_TYPES.find((item) => item.value === type);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const body: CreateProviderBody = { name: name.trim(), provider_type: type };
    if (baseUrl.trim() !== '') body.base_url = baseUrl.trim();
    if (apiKey !== '') body.api_key = apiKey;
    setError(undefined);
    let provider;
    try {
      provider = await createProvider(body).unwrap();
      setApiKey('');
    } catch (caught) {
      setError(toApiError(caught as Parameters<typeof toApiError>[0]));
      return;
    } finally {
      reset(); // drop the request (and the key) from the RTK Query cache at once
    }
    setSettingUp(true);
    const standardChatModel = await setUpStandardChatModel(provider);
    const standardProfile = await setUpStandardProfile(provider);
    setSettingUp(false);
    const state: StandardProfileState = {
      ...(standardChatModel === undefined ? {} : { standardChatModel }),
      ...(standardProfile === undefined ? {} : { standardProfile }),
    };
    void navigate(`/admin/providers/${provider.id}`, { state });
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('providers.add')}</Heading>
      </CardHeader>
      <CardBody>
        <form onSubmit={(event) => void onSubmit(event)} noValidate autoComplete="off">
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
              <FormControl isRequired>
                <FormLabel>{t('providers.type')}</FormLabel>
                <Select
                  value={type}
                  onChange={(event) => {
                    setType(event.target.value as ProviderType);
                  }}
                >
                  {PROVIDER_TYPES.map((item) => (
                    <option key={item.value} value={item.value}>
                      {providerTypeLabel(item.value, lookup)}
                    </option>
                  ))}
                </Select>
              </FormControl>
              <FormControl
                isRequired={meta?.defaultUrl === undefined}
                isInvalid={fields.base_url !== undefined}
              >
                <FormLabel>{t('providers.baseUrl')}</FormLabel>
                <Input
                  value={baseUrl}
                  placeholder={meta?.defaultUrl ?? 'http://ollama.internal:11434'}
                  onChange={(event) => {
                    setBaseUrl(event.target.value);
                  }}
                />
                <FormErrorMessage>{fields.base_url}</FormErrorMessage>
                <FormHelperText>{t('providers.baseUrlHint')}</FormHelperText>
              </FormControl>
              <FormControl isRequired={meta?.keyRequired ?? false} isInvalid={fields.api_key !== undefined}>
                <FormLabel>{t('providers.apiKey')}</FormLabel>
                <Input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={apiKey}
                  onChange={(event) => {
                    setApiKey(event.target.value);
                  }}
                />
                <FormErrorMessage>{fields.api_key}</FormErrorMessage>
                <FormHelperText>{t('providers.apiKeyHint')}</FormHelperText>
              </FormControl>
            </SimpleGrid>
            {error !== undefined && Object.keys(fields).length === 0 && (
              <ApiErrorAlert error={error} title={t('providers.notAdded')} />
            )}
            {error?.code === 'endpoint_not_allowed' && (
              <Text fontSize="sm" color="status.danger">
                {messageFor(error, lookup)}
              </Text>
            )}
            <Button
              type="submit"
              colorScheme="brand"
              alignSelf="flex-start"
              isLoading={isLoading || settingUp}
              {...(settingUp ? { loadingText: t('standardProfile.settingUp') } : {})}
            >
              {t('providers.add')}
            </Button>
          </Stack>
        </form>
      </CardBody>
    </Card>
  );
}

function ProvidersList() {
  const { t, lookup } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.providersManage);
  const pager = useCursorPager();
  const providers = useListProvidersQuery(pager.cursor !== undefined ? { cursor: pager.cursor } : {});

  return (
    <Stack spacing={6}>
      <Flex
        direction={{ base: 'column', md: 'row' }}
        justify="space-between"
        align={{ base: 'stretch', md: 'flex-start' }}
        gap={4}
      >
        <Heading as="h1" size="lg">
          {t('providers.title')}
        </Heading>
        <Link as={RouterLink} to="/admin/embedding-profiles" color="fg.accent">
          {t('providers.embeddingProfiles')}
        </Link>
      </Flex>
      <Card>
        <CardBody>
          {providers.isLoading && <PageSpinner />}
          {providers.isError && (
            <ApiErrorAlert error={toApiError(providers.error)} title={t('providers.loadFailed')} />
          )}
          {providers.data !== undefined && (
            <Stack spacing={4}>
              <TableContainer>
                <Table size="sm">
                  <Thead>
                    <Tr>
                      <Th>{t('common.name')}</Th>
                      <Th>{t('providers.type')}</Th>
                      <Th>{t('providers.baseUrl')}</Th>
                      <Th>{t('providers.key')}</Th>
                      <Th>{t('common.status')}</Th>
                    </Tr>
                  </Thead>
                  <Tbody>
                    {providers.data.items.map((provider) => (
                      <Tr key={provider.id}>
                        <Td>
                          <Link as={RouterLink} to={`/admin/providers/${provider.id}`} color="fg.accent">
                            {provider.name}
                          </Link>
                        </Td>
                        <Td>{providerTypeLabel(provider.provider_type, lookup)}</Td>
                        <Td maxW="xs" whiteSpace="normal" wordBreak="break-all">
                          {provider.base_url}
                        </Td>
                        <Td>
                          <KeySummary provider={provider} />
                        </Td>
                        <Td>
                          <HStack>
                            <EnabledBadge enabled={provider.enabled} />
                            <LastTestBadge lastTest={provider.last_test} />
                          </HStack>
                        </Td>
                      </Tr>
                    ))}
                  </Tbody>
                </Table>
              </TableContainer>
              {providers.data.items.length === 0 && <Text color="fg.subtle">{t('providers.empty')}</Text>}
              {pager.cursor === undefined &&
                providers.data.next_cursor === null &&
                !providers.data.items.some((provider) =>
                  EMBEDDING_PROVIDER_TYPES.includes(provider.provider_type),
                ) && (
                  <Alert status="info" borderRadius="md" data-testid="no-search-provider">
                    <AlertIcon />
                    {t('providers.noSearchProvider')}
                  </Alert>
                )}
              <Pager pager={pager} nextCursor={providers.data.next_cursor} />
            </Stack>
          )}
        </CardBody>
      </Card>
      {canManage && <CreateProviderForm />}
    </Stack>
  );
}

export function ProvidersPage() {
  return (
    <RequirePermission permission={PERMISSIONS.providersRead}>
      <ProvidersList />
    </RequirePermission>
  );
}

import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Heading,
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
import { useState } from 'react';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageHeader } from '../../shared/components/layout';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { RequirePermission } from '../auth/RequirePermission';
import { LocalModelCard } from './LocalModelCard';
import {
  useChooseEmbeddingProviderMutation,
  useGetEmbeddingProvidersQuery,
  type EmbeddingProviders,
  type LocalModel,
} from './localModelApi';

/** While something moves, and while a loaded model may leave the memory by itself. */
const BUSY_POLL_MS = 2000;
const LOADED_POLL_MS = 15_000;

function pollingFor(model: LocalModel | undefined): number {
  if (model === undefined) return 0;
  const { installation_status: files, runtime_status: memory } = model;
  if (files === 'downloading' || files === 'verifying' || files === 'deleting') return BUSY_POLL_MS;
  if (memory === 'loading' || memory === 'unloading') return BUSY_POLL_MS;
  return model.is_loaded ? LOADED_POLL_MS : 0;
}

function ModelsCard({ providers, canManage }: { providers: EmbeddingProviders; canManage: boolean }) {
  const { t, formatNumber } = useI18n();
  const [choose, { error, originalArgs, isLoading }] = useChooseEmbeddingProviderMutation();
  const pending =
    isLoading && originalArgs !== undefined && 'embedding_profile_id' in originalArgs
      ? originalArgs.embedding_profile_id
      : undefined;

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('embeddingModels.defaultTitle')}
        </Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          <Text fontSize="sm" color="fg.subtle">
            {t('embeddingModels.defaultHint')}
          </Text>
          {providers.items.length === 0 ? (
            <Text color="fg.subtle">{t('profiles.empty')}</Text>
          ) : (
            <TableContainer>
              <Table size="sm">
                <Thead>
                  <Tr>
                    <Th>{t('common.name')}</Th>
                    <Th>{t('profiles.model')}</Th>
                    <Th isNumeric>{t('profiles.dimensions')}</Th>
                    <Th isNumeric>{t('kb.title')}</Th>
                    <Th />
                  </Tr>
                </Thead>
                <Tbody>
                  {providers.items.map((item) => (
                    <Tr key={item.embedding_profile_id}>
                      <Td>
                        <Text>{item.name}</Text>
                        {item.provider_name !== item.name && (
                          <Text fontSize="sm" color="fg.subtle">
                            {item.provider_name}
                          </Text>
                        )}
                      </Td>
                      <Td fontFamily="mono">{item.model_id}</Td>
                      <Td isNumeric>{item.dimensions}</Td>
                      <Td isNumeric>{formatNumber(item.knowledge_bases)}</Td>
                      <Td isNumeric>
                        {item.is_default ? (
                          <Badge colorScheme="green">{t('embeddingModels.isDefault')}</Badge>
                        ) : (
                          canManage && (
                            <Button
                              size="sm"
                              flexShrink={0}
                              whiteSpace="nowrap"
                              isLoading={pending === item.embedding_profile_id}
                              isDisabled={!item.provider_enabled}
                              aria-label={`${t('embeddingModels.use')}: ${item.name}`}
                              onClick={() => void choose({ embedding_profile_id: item.embedding_profile_id })}
                            >
                              {t('embeddingModels.use')}
                            </Button>
                          )
                        )}
                      </Td>
                    </Tr>
                  ))}
                </Tbody>
              </Table>
            </TableContainer>
          )}
          {error !== undefined && <ApiErrorAlert error={toApiError(error)} title={t('common.notSaved')} />}
        </Stack>
      </CardBody>
    </Card>
  );
}

function EmbeddingProvidersView() {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.providersManage);
  // The previous answer decides how soon to ask again.
  const [pollingInterval, setPollingInterval] = useState(0);
  const providers = useGetEmbeddingProvidersQuery(undefined, {
    pollingInterval,
    skipPollingIfUnfocused: true,
    refetchOnMountOrArgChange: true,
  });
  const next = pollingFor(providers.data?.bge_m3);
  if (next !== pollingInterval) setPollingInterval(next);

  return (
    <Stack spacing={6}>
      <PageHeader
        title={t('admin.section.embeddingProviders.title')}
        description={t('admin.section.embeddingProviders.description')}
      />
      {providers.isLoading && <PageSpinner />}
      {providers.isError && (
        <ApiErrorAlert error={toApiError(providers.error)} title={t('profiles.loadFailed')} />
      )}
      {providers.data !== undefined && (
        <>
          <ModelsCard providers={providers.data} canManage={canManage} />
          <LocalModelCard model={providers.data.bge_m3} canManage={canManage} />
        </>
      )}
    </Stack>
  );
}

export function EmbeddingProvidersPage() {
  return (
    <RequirePermission permission={PERMISSIONS.providersRead}>
      <EmbeddingProvidersView />
    </RequirePermission>
  );
}

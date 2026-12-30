import {
  Alert,
  AlertDescription,
  AlertIcon,
  AlertTitle,
  Box,
  Button,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormLabel,
  Heading,
  List,
  ListItem,
  Progress,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useEffect, useState } from 'react';

import { useAppDispatch } from '../../app/store/hooks';
import { useI18n } from '../../i18n/context';
import {
  ASSISTANTS_TAG,
  baseApi,
  EMBEDDING_MIGRATIONS_TAG,
  EMBEDDING_PROVIDERS_TAG,
  KNOWLEDGE_BASES_TAG,
} from '../../shared/api/baseApi';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { fieldErrorMessage } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { ActionRow } from '../../shared/components/layout';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Select } from '../../shared/components/Select';
import { useListEmbeddingProfilesQuery } from '../providers/providersApi';
import {
  useCancelEmbeddingMigrationMutation,
  useGetEmbeddingMigrationQuery,
  useListRunningMigrationsQuery,
  useRetryEmbeddingMigrationMutation,
  useStartEmbeddingMigrationMutation,
  type EmbeddingMigration,
} from './embeddingMigrationsApi';
import { ingestionErrorMessage } from './format';
import { useGetKnowledgeBaseQuery, type KnowledgeBase } from './knowledgeApi';

const POLL_MS = 3000;

function RunningMigration({ migration, target }: { migration: EmbeddingMigration; target: string }) {
  const { t, lookup, formatNumber } = useI18n();
  const [retry, retrying] = useRetryEmbeddingMigrationMutation();
  const [cancel, cancelling] = useCancelEmbeddingMigrationMutation();
  const { progress } = migration;
  const error = retrying.error ?? cancelling.error;

  return (
    <Stack spacing={3} data-testid="embedding-migration">
      <Text>{t('kbModel.movingTo', { name: target })}</Text>
      {migration.knowledge_bases.length > 1 && (
        <Text fontSize="sm" color="fg.subtle">
          {migration.knowledge_bases.map((item) => item.name).join(', ')}
        </Text>
      )}
      {progress !== null && (
        <>
          <Progress
            value={progress.documents_ready}
            max={Math.max(progress.documents_total, 1)}
            size="sm"
            borderRadius="full"
            aria-label={t('kbModel.movingTo', { name: target })}
          />
          <Text fontSize="sm">
            {t('kbModel.progress', {
              ready: formatNumber(progress.documents_ready),
              total: formatNumber(progress.documents_total),
            })}
          </Text>
        </>
      )}
      {progress !== null && progress.documents_failed > 0 && (
        <Alert status="warning" alignItems="flex-start">
          <AlertIcon />
          <Box minW={0}>
            <AlertTitle>
              {t('kbModel.failedDocuments', { number: formatNumber(progress.documents_failed) })}
            </AlertTitle>
            <AlertDescription display="block">
              <List mt={2} fontSize="sm">
                {progress.failed_documents.map((item) => (
                  <ListItem key={item.document_id}>
                    {item.filename}
                    {item.error_code !== null && ` — ${ingestionErrorMessage(item.error_code, lookup)}`}
                  </ListItem>
                ))}
              </List>
            </AlertDescription>
          </Box>
        </Alert>
      )}
      <ActionRow>
        {progress !== null && progress.documents_failed > 0 && (
          <Button size="sm" isLoading={retrying.isLoading} onClick={() => void retry(migration.id)}>
            {t('jobs.retry')}
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          isLoading={cancelling.isLoading}
          onClick={() => void cancel(migration.id)}
        >
          {t('common.cancel')}
        </Button>
      </ActionRow>
      {error !== undefined && <ApiErrorAlert error={toApiError(error)} title={t('common.notDone')} />}
    </Stack>
  );
}

function KnowledgeBaseName({ id }: { id: string }) {
  const { data } = useGetKnowledgeBaseQuery(id);
  return <ListItem>{data?.name ?? id}</ListItem>;
}

/** The knowledge bases that have to move together with this one: they share an assistant. */
function missingGroup(error: ApiError | undefined): string[] {
  return error?.code === 'embedding_migration_incomplete_group'
    ? (error.lists?.missing_knowledge_base_ids ?? [])
    : [];
}

/**
 * The embedding model of a knowledge base and its change. Search answers with the current model until every
 * document has vectors of the new one (ADR-042).
 */
export function EmbeddingModelCard({ kb }: { kb: KnowledgeBase }) {
  const { t, lookup } = useI18n();
  const dispatch = useAppDispatch();
  const profiles = useListEmbeddingProfilesQuery({});
  const running = useListRunningMigrationsQuery(undefined);
  const [start, starting] = useStartEmbeddingMigrationMutation();
  const [target, setTarget] = useState('');
  const [group, setGroup] = useState<string[]>([]);
  const found = running.data?.items.find((item) => item.knowledge_bases.some(({ id }) => id === kb.id));
  // Followed after it leaves the list of running ones: to show how it ended.
  const [followed, setFollowed] = useState<string>();
  if (found !== undefined && found.id !== followed) setFollowed(found.id);
  const [polling, setPolling] = useState(true);
  const current = useGetEmbeddingMigrationQuery(followed ?? '', {
    skip: followed === undefined,
    pollingInterval: polling ? POLL_MS : 0,
    skipPollingIfUnfocused: true,
  });
  const migration = followed === undefined ? undefined : current.data;
  const isRunning = migration?.status === 'running';
  if (migration !== undefined && isRunning !== polling) setPolling(isRunning);

  const finished = migration !== undefined && !isRunning ? migration.id : undefined;
  useEffect(() => {
    if (finished !== undefined) {
      dispatch(
        baseApi.util.invalidateTags([
          KNOWLEDGE_BASES_TAG,
          ASSISTANTS_TAG,
          EMBEDDING_MIGRATIONS_TAG,
          EMBEDDING_PROVIDERS_TAG,
        ]),
      );
    }
  }, [dispatch, finished]);

  const items = profiles.data?.items ?? [];
  const nameOf = (id: string) => items.find((profile) => profile.id === id)?.name ?? '—';
  const options = items.filter(
    (profile) => profile.status === 'active' && profile.id !== kb.embedding_profile_id,
  );
  const selected = options.some((profile) => profile.id === target) ? target : '';
  const error = starting.error === undefined ? undefined : toApiError(starting.error);
  const missing = missingGroup(error);
  const field = error?.fieldErrors?.[0];

  const onStart = async (alsoMove: string[]) => {
    try {
      const started = await start({
        target_profile_id: selected,
        knowledge_base_ids: [kb.id, ...alsoMove],
      }).unwrap();
      setFollowed(started.id);
      setPolling(true);
      setTarget('');
      setGroup([]);
    } catch {
      setGroup(alsoMove); // Shown below.
    }
  };

  let body;
  if (profiles.isLoading || running.isLoading) {
    body = <PageSpinner />;
  } else if (profiles.isError || running.isError) {
    body = (
      <ApiErrorAlert error={toApiError(profiles.error ?? running.error)} title={t('profiles.loadFailed')} />
    );
  } else if (isRunning) {
    body = <RunningMigration migration={migration} target={nameOf(migration.target_profile_id)} />;
  } else {
    body = (
      <>
        <Text>{`${t('kb.embeddingProfile')}: ${nameOf(kb.embedding_profile_id)}`}</Text>
        {migration?.status === 'completed' && (
          <Alert status="success" borderRadius="md">
            <AlertIcon />
            <AlertDescription>{t('kbModel.completed')}</AlertDescription>
          </Alert>
        )}
        {migration?.status === 'failed' && (
          <Alert status="error" borderRadius="md">
            <AlertIcon />
            <AlertDescription>
              {lookup(`error.${migration.error_code ?? ''}`) ?? t('common.notDone')}
            </AlertDescription>
          </Alert>
        )}
        {options.length === 0 ? (
          <Text fontSize="sm" color="fg.subtle">
            {t('kbModel.noOther')}
          </Text>
        ) : (
          <Stack spacing={3}>
            <FormControl>
              <FormLabel>{t('kbModel.target')}</FormLabel>
              <Select
                value={selected}
                placeholder={t('usage.limitForm.choose')}
                onChange={(id) => {
                  starting.reset();
                  setGroup([]);
                  setTarget(id);
                }}
                options={options.map((profile) => ({
                  value: profile.id,
                  label: profile.name,
                  description: `${profile.model_id}, ${String(profile.dimensions)}`,
                }))}
              />
            </FormControl>
            {selected !== '' && (
              <Alert status="warning" alignItems="flex-start" data-testid="reindex-warning">
                <AlertIcon />
                <AlertDescription>{t('kbModel.hint')}</AlertDescription>
              </Alert>
            )}
            {error !== undefined && (
              <ApiErrorAlert
                error={error}
                title={t('common.notDone')}
                {...(field !== undefined ? { message: fieldErrorMessage(field, lookup) } : {})}
              />
            )}
            {missing.length > 0 && (
              <List fontSize="sm" data-testid="move-together">
                {[...group, ...missing].map((id) => (
                  <KnowledgeBaseName key={id} id={id} />
                ))}
              </List>
            )}
            <Button
              size="sm"
              alignSelf="flex-start"
              isDisabled={selected === ''}
              isLoading={starting.isLoading}
              onClick={() => void onStart([...group, ...missing])}
            >
              {missing.length > 0 ? t('kbModel.startTogether') : t('kbModel.start')}
            </Button>
          </Stack>
        )}
      </>
    );
  }

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('kbModel.title')}
        </Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>{body}</Stack>
      </CardBody>
    </Card>
  );
}

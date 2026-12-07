import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Box,
  Button,
  Card,
  CardBody,
  CardHeader,
  Code,
  Divider,
  Flex,
  FormControl,
  FormLabel,
  Heading,
  HStack,
  IconButton,
  Input,
  Menu,
  MenuButton,
  MenuItem,
  MenuList,
  SimpleGrid,
  Spacer,
  Stack,
  Text,
  Wrap,
} from '@chakra-ui/react';
import { useEffect, useRef, useState, type FormEvent, type ReactElement, type ReactNode } from 'react';
import { Link as RouterLink, useSearchParams } from 'react-router';

import { useAppDispatch } from '../../app/store/hooks';
import { baseApi } from '../../shared/api/baseApi';
import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import {
  AccountCircleIcon,
  AddIcon,
  CloudIcon,
  FolderIcon,
  KeyIcon,
  LockIcon,
  MoreIcon,
  RefreshIcon,
  ScheduleIcon,
  SyncIcon,
} from '../../shared/components/icons';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { Select } from '../../shared/components/Select';
import { ConfirmButton } from '../admin/components';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { ErrorNotice } from './ErrorNotice';
import { FolderPicker } from './FolderPicker';
import {
  formatTime,
  intervalLabel,
  EXTERNAL_TYPES,
  INTERVALS,
  isWebUrl,
  browser,
  oauthFailureMessage,
  providerOf,
  sourceApiMessage,
  sourceErrorMessage,
  type ExternalType,
  type Provider,
} from './format';
import {
  isActiveJob,
  SYNC_POLL_INTERVAL_MS,
  syncedTags,
  useCreateSourceMutation,
  useDeleteSourceMutation,
  useDisconnectSourceMutation,
  useListSourcesQuery,
  useListSyncJobsQuery,
  useStartOAuthMutation,
  useSubmitOAuthCodeMutation,
  useSyncSourceMutation,
  useUpdateSourceMutation,
  useValidateSourceMutation,
  type DataSource,
  type SourceStatus,
  type SyncJob,
  type Validation,
} from './sourcesApi';

/** A status from the API: translated when the catalog knows it, else as it is. */
function useStatusLabel() {
  const { lookup } = useI18n();
  return (prefix: string, value: string) => lookup(`${prefix}.${value}`) ?? value;
}

const STATUS_COLORS: Record<SourceStatus, string> = {
  active: 'green',
  paused: 'gray',
  error: 'red',
  disconnected: 'yellow',
};

const JOB_COLORS: Record<string, string> = {
  queued: 'gray',
  running: 'blue',
  succeeded: 'green',
  failed: 'red',
  dead: 'red',
  cancelled: 'yellow',
};

const LAST_STATUS_COLORS: Record<string, string> = {
  succeeded: 'green',
  failed: 'red',
  cancelled: 'yellow',
};

function OAuthNotice({ sources }: { sources: DataSource[] }) {
  const i18n = useI18n();
  const { t } = i18n;
  const [params, setParams] = useSearchParams();
  // Read once: the parameters are removed from the address so a reload does not show the notice again.
  const [notice] = useState(() => ({
    oauth: params.get('oauth'),
    source: params.get('source'),
    reason: params.get('reason'),
  }));
  useEffect(() => {
    if (params.has('oauth') || params.has('source') || params.has('reason')) {
      const next = new URLSearchParams(params);
      ['oauth', 'source', 'reason'].forEach((key) => {
        next.delete(key);
      });
      // Stay on this tab of the knowledge base page once the redirect parameters are gone.
      next.set('tab', 'sources');
      setParams(next, { replace: true });
    }
  }, [params, setParams]);

  if (notice.oauth !== 'connected' && notice.oauth !== 'failed') return null;
  const source = sources.find((item) => item.id === notice.source);
  const name = source?.name;
  if (notice.oauth === 'connected') {
    return (
      <Alert status="success" borderRadius="md" data-testid="oauth-notice">
        <AlertIcon />
        <AlertDescription>
          {name !== undefined ? t('sources.connectedNamed', { name }) : t('sources.connected')}{' '}
          {t('sources.connectedNext')}
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <Alert status="error" borderRadius="md" data-testid="oauth-notice">
      <AlertIcon />
      <AlertDescription>
        {oauthFailureMessage(
          notice.reason,
          source !== undefined ? providerOf(source.type, t) : undefined,
          i18n,
        )}
      </AlertDescription>
    </Alert>
  );
}

function AddSourceForm({ kbId }: { kbId: string }) {
  const { t } = useI18n();
  const [createSource, state] = useCreateSourceMutation();
  // Only a hint: the settings page and the API check the permission again.
  const canConfigure = useHasPermission(PERMISSIONS.systemConnectorsManage);
  const [name, setName] = useState('');
  const [type, setType] = useState<ExternalType>('google_drive');
  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await createSource({ kbId, name: name.trim(), type }).unwrap();
      setName('');
    } catch {
      // Shown from the mutation state.
    }
  };
  return (
    <form onSubmit={(event) => void onSubmit(event)} noValidate>
      <Stack spacing={3}>
        <HStack align="flex-end" wrap="wrap">
          <FormControl width="auto">
            <FormLabel>{t('sources.provider')}</FormLabel>
            <Select
              value={type}
              onChange={setType}
              leftIcon={<CloudIcon boxSize={4} />}
              options={EXTERNAL_TYPES.map((external) => ({
                value: external,
                label: providerOf(external, t).service,
              }))}
            />
          </FormControl>
          <FormControl flex="1" minW="12rem">
            <FormLabel>{t('sources.name')}</FormLabel>
            <Input
              value={name}
              maxLength={200}
              placeholder={t('sources.namePlaceholder')}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          </FormControl>
          <Button
            type="submit"
            variant="primary"
            leftIcon={<AddIcon boxSize={4} />}
            isLoading={state.isLoading}
            isDisabled={name.trim() === ''}
          >
            {t('sources.add')}
          </Button>
        </HStack>
        <ErrorNotice error={state.error} provider={providerOf(type, t)} title={t('sources.notAdded')} />
        {canConfigure &&
          state.error !== undefined &&
          toApiError(state.error).code === 'connector_not_configured' && (
            <Button
              as={RouterLink}
              to="/admin/connectors"
              variant="secondary"
              alignSelf="flex-start"
              data-testid="configure-connector"
            >
              {t('sources.configureConnector', { service: providerOf(type, t).service })}
            </Button>
          )}
      </Stack>
    </form>
  );
}

/** One "label → value" line of a source, with an icon (a `dt`/`dd` pair of the details list). */
function Detail({
  icon,
  label,
  children,
  testId,
  wide = false,
}: {
  icon: ReactElement;
  label: string;
  children: ReactNode;
  testId?: string;
  wide?: boolean;
}) {
  return (
    <Flex gap={3} align="flex-start" minW={0} gridColumn={wide ? '1 / -1' : 'auto'}>
      <Flex
        aria-hidden
        boxSize={8}
        flexShrink={0}
        borderRadius="lg"
        bg="bg.sidebar"
        color="fg.muted"
        align="center"
        justify="center"
      >
        {icon}
      </Flex>
      <Box minW={0} flex="1">
        <Text as="dt" fontSize="xs" fontWeight={700} color="fg.subtle" textTransform="none">
          {label}
        </Text>
        <Box as="dd" fontSize="sm" color="fg.default" data-testid={testId} minW={0}>
          {children}
        </Box>
      </Box>
    </Flex>
  );
}

function JobLine({ job, provider }: { job: SyncJob; provider: Provider }) {
  const { lookup } = useI18n();
  const status = useStatusLabel();
  const counts = Object.entries(job.stats).filter(([, value]) => value > 0);
  return (
    <Stack spacing={1} data-testid="latest-sync-job">
      <HStack spacing={2} wrap="wrap">
        <Text>{status('sources.mode', job.mode)}</Text>
        <Badge colorScheme={JOB_COLORS[job.status] ?? 'gray'}>{status('jobStatus', job.status)}</Badge>
      </HStack>
      {counts.length > 0 && (
        <Text color="fg.muted">
          {counts
            .map(
              ([key, value]) => lookup(`sources.stat.${key}`, { count: value }) ?? `${String(value)} ${key}`,
            )
            .join(', ')}
        </Text>
      )}
      {job.error !== null && (
        <Text color="status.danger">{sourceErrorMessage(job.error.code, provider, lookup)}</Text>
      )}
    </Stack>
  );
}

/** The latest sync job, refreshed while it is queued or running; when it ends, the documents reload. */
function useLatestJob(source: DataSource, enabled: boolean) {
  const dispatch = useAppDispatch();
  const [active, setActive] = useState(false);
  const jobs = useListSyncJobsQuery(source.id, {
    skip: !enabled,
    pollingInterval: active ? SYNC_POLL_INTERVAL_MS : 0,
    skipPollingIfUnfocused: true,
  });
  const job = jobs.data?.items[0];
  const nowActive = job !== undefined && isActiveJob(job.status);
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !nowActive) {
      dispatch(baseApi.util.invalidateTags([...syncedTags(source.knowledge_base_id)]));
    }
    wasActive.current = nowActive;
  }, [dispatch, nowActive, source.knowledge_base_id]);
  if (nowActive !== active) setActive(nowActive);
  const refetch = () => {
    if (enabled) void jobs.refetch();
  };
  return { job, refetch };
}

function ValidationNotice({ result, provider }: { result: Validation; provider: Provider }) {
  const { t, lookup } = useI18n();
  const ok = result.status === 'ok';
  return (
    <Alert status={ok ? 'success' : 'error'} borderRadius="md" data-testid="validation-result">
      <AlertIcon />
      <AlertDescription>
        {ok
          ? result.folder_accessible === false
            ? t('sources.validOkNoFolder')
            : t('sources.validOk')
          : t('sources.validFailed', {
              reason: sourceErrorMessage(result.error_code ?? 'connector_error', provider, lookup),
            })}
      </AlertDescription>
    </Alert>
  );
}

/** A connection the provider finishes by showing a code to paste here (Yandex, ADR-040 §1a). */
interface CodeStart {
  state: string;
  url: string;
  /** Each start gets a fresh form, even if it reused nothing of the previous one. */
  run: number;
}

function CodeEntry({
  source,
  provider,
  start,
  onConnected,
  onCancel,
}: {
  source: DataSource;
  provider: Provider;
  start: CodeStart;
  onConnected: () => void;
  onCancel: () => void;
}) {
  const i18n = useI18n();
  const { t, lookup } = i18n;
  const [code, setCode] = useState('');
  const [submitCode, submitState] = useSubmitOAuthCodeMutation();
  const error = submitState.error !== undefined ? toApiError(submitState.error) : undefined;
  const attemptsLeft = error?.code === 'oauth_code_invalid' ? error.extensions?.attempts_left : undefined;
  const canRetry = attemptsLeft !== undefined && attemptsLeft !== '0';
  // Any other answer ended the start on the server: only "Connect" again begins a new one.
  const ended = error !== undefined && error.code?.startsWith('oauth_') === true && !canRetry;
  const message =
    error === undefined
      ? undefined
      : canRetry
        ? t('sources.code.wrong', { count: Number(attemptsLeft) })
        : error.code?.startsWith('oauth_') === true
          ? oauthFailureMessage(error.code, provider, i18n)
          : sourceApiMessage(error, provider, lookup);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await submitCode({
        kbId: source.knowledge_base_id,
        id: source.id,
        state: start.state,
        code: code.trim(),
      }).unwrap();
      onConnected();
    } catch {
      setCode('');
    }
  };

  return (
    <Box
      as="form"
      onSubmit={(event: FormEvent) => void onSubmit(event)}
      noValidate
      p={4}
      borderWidth="1px"
      borderColor="border.subtle"
      borderRadius="lg"
      data-testid="oauth-code"
    >
      <Stack spacing={3}>
        <Heading size="xs">{t('sources.code.title')}</Heading>
        <Text fontSize="sm" color="fg.subtle">
          {t('sources.code.hint', { company: provider.company })}
        </Text>
        {!ended && (
          <FormControl isInvalid={message !== undefined}>
            <FormLabel fontSize="sm">{t('sources.code.label')}</FormLabel>
            <Input
              value={code}
              onChange={(event) => {
                setCode(event.target.value);
              }}
              autoComplete="one-time-code"
              spellCheck={false}
              maxLength={2048}
              maxW="20rem"
              autoFocus
            />
          </FormControl>
        )}
        {message !== undefined && (
          <Alert status="error" borderRadius="md" fontSize="sm" data-testid="oauth-code-error">
            <AlertIcon />
            <AlertDescription>{message}</AlertDescription>
          </Alert>
        )}
        <Flex gap={2} wrap="wrap">
          {!ended && (
            <Button
              type="submit"
              size="sm"
              variant="primary"
              isLoading={submitState.isLoading}
              isDisabled={code.trim() === ''}
            >
              {t('sources.code.submit')}
            </Button>
          )}
          {!ended && (
            <Button
              as="a"
              href={start.url}
              target="_blank"
              rel="noopener noreferrer"
              size="sm"
              variant="secondary"
            >
              {t('sources.code.open', { company: provider.company })}
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={onCancel}>
            {t('sources.code.cancel')}
          </Button>
        </Flex>
      </Stack>
    </Box>
  );
}

function SourceItem({
  source,
  canManage,
  canSync,
  canReadJobs,
}: {
  source: DataSource;
  canManage: boolean;
  canSync: boolean;
  canReadJobs: boolean;
}) {
  const { t, lookup, formatDateTime } = useI18n();
  const status = useStatusLabel();
  const kbId = source.knowledge_base_id;
  const provider = providerOf(source.type, t);
  const [startOAuth, oauthState] = useStartOAuthMutation();
  const [syncSource, syncState] = useSyncSourceMutation();
  const [validateSource, validateState] = useValidateSourceMutation();
  const [updateSource, updateState] = useUpdateSourceMutation();
  const [disconnectSource, disconnectState] = useDisconnectSourceMutation();
  const [deleteSource, deleteState] = useDeleteSourceMutation();
  const [picking, setPicking] = useState(false);
  const [codeStart, setCodeStart] = useState<CodeStart | null>(null);
  const [codeConnected, setCodeConnected] = useState(false);
  const codeRuns = useRef(0);
  const { job, refetch } = useLatestJob(source, canReadJobs);
  const credentials = source.credentials;
  const connected = credentials !== null && credentials.status === 'valid';
  const syncing = job !== undefined && isActiveJob(job.status);
  const canRunSync = canSync && source.status === 'active';
  const hasMore = canRunSync || (canManage && credentials !== null);

  const connect = async () => {
    try {
      const { authorization_url: url, completion, state } = await startOAuth(source.id).unwrap();
      if (!isWebUrl(url)) return;
      if (completion === 'code' && state !== null) {
        // The provider shows the code on its own page: this one stays open for it (ADR-040 §1a).
        setCodeConnected(false);
        codeRuns.current += 1;
        setCodeStart({ state, url, run: codeRuns.current });
        browser.open(url);
      } else {
        browser.assign(url);
      }
    } catch {
      // Shown from the mutation state.
    }
  };
  const sync = async (mode: 'incremental' | 'reconciliation') => {
    try {
      await syncSource({ kbId, id: source.id, mode }).unwrap();
      refetch();
    } catch {
      // Shown from the mutation state.
    }
  };
  const interval = source.sync?.interval_minutes ?? null;

  return (
    <Stack
      spacing={4}
      p={{ base: 4, md: 5 }}
      borderWidth="1px"
      borderColor="border.subtle"
      borderRadius="xl"
      bg="bg.surface"
      data-testid={`source-${source.id}`}
    >
      <Flex align="center" gap={3} wrap="wrap">
        <Flex
          aria-hidden
          boxSize={10}
          borderRadius="xl"
          bg="bg.active"
          color="fg.accent"
          align="center"
          justify="center"
          flexShrink={0}
        >
          <CloudIcon boxSize={5} />
        </Flex>
        <Box minW={0} flex="1">
          <Heading size="sm" noOfLines={1}>
            {source.name}
          </Heading>
          <Text fontSize="sm" color="fg.subtle">
            {provider.service}
          </Text>
        </Box>
        <Badge colorScheme={STATUS_COLORS[source.status]}>{status('sourceStatus', source.status)}</Badge>
      </Flex>

      <SimpleGrid as="dl" columns={{ base: 1, md: 2 }} spacingX={6} spacingY={4}>
        <Detail
          icon={<AccountCircleIcon boxSize={4} />}
          label={t('sources.detail.account')}
          testId="source-account"
        >
          {credentials === null ? (
            <Text color="fg.muted">{t('sources.notConnected', { account: provider.account })}</Text>
          ) : (
            <HStack spacing={2} wrap="wrap">
              <Text noOfLines={1} wordBreak="break-all">
                {credentials.account_label ?? t('sources.accountUnknown')}
              </Text>
              {credentials.status !== 'valid' && (
                <Badge colorScheme="red">{status('credentialStatus', credentials.status)}</Badge>
              )}
            </HStack>
          )}
        </Detail>
        <Detail icon={<FolderIcon boxSize={4} />} label={t('sources.detail.folder')} testId="source-folder">
          {source.folder !== null ? (
            <Text noOfLines={1}>{source.folder.name ?? source.folder.id}</Text>
          ) : (
            <Text color="fg.muted">{t('sources.folderNotChosen')}</Text>
          )}
        </Detail>
        <Detail
          icon={<ScheduleIcon boxSize={4} />}
          label={t('sources.detail.schedule')}
          testId="source-schedule"
        >
          {canManage ? (
            <Select
              size="sm"
              mt={1}
              maxW="16rem"
              aria-label={t('sources.schedule.label')}
              value={interval !== null ? String(interval) : ''}
              isDisabled={updateState.isLoading}
              onChange={(value) => {
                void updateSource({
                  kbId,
                  id: source.id,
                  sync_interval_minutes: value === '' ? null : Number(value),
                });
              }}
              options={[
                ...INTERVALS.map((item) => ({ value: item.value, label: t(item.label) })),
                // An interval set through the API that the list does not offer stays visible.
                ...(interval !== null && !INTERVALS.some((item) => item.value === String(interval))
                  ? [{ value: String(interval), label: intervalLabel(interval, t) }]
                  : []),
              ]}
            />
          ) : (
            <Text>{intervalLabel(interval, t)}</Text>
          )}
        </Detail>
        <Detail
          icon={<SyncIcon boxSize={4} />}
          label={t('sources.detail.lastSync')}
          testId="source-last-sync"
        >
          {source.sync?.last_sync_at != null ? (
            <Stack spacing={1}>
              <HStack spacing={2} wrap="wrap">
                <Text>{formatTime(source.sync.last_sync_at, formatDateTime)}</Text>
                {source.sync.last_status !== null && (
                  <Badge colorScheme={LAST_STATUS_COLORS[source.sync.last_status] ?? 'gray'}>
                    {status('sources.lastStatus', source.sync.last_status)}
                  </Badge>
                )}
              </HStack>
              {source.sync.next_sync_at !== null && (
                <Text fontSize="xs" color="fg.subtle">
                  {t('sources.nextSync', { time: formatTime(source.sync.next_sync_at, formatDateTime) })}
                </Text>
              )}
            </Stack>
          ) : (
            <Text color="fg.muted">{t('sources.neverSynced')}</Text>
          )}
          {source.sync?.last_error != null && (
            <Text mt={1} color="status.danger" data-testid="last-sync-error">
              {sourceErrorMessage(source.sync.last_error, provider, lookup)}
            </Text>
          )}
        </Detail>
        {job !== undefined && (
          <Detail icon={<RefreshIcon boxSize={4} />} label={t('sources.detail.latestJob')}>
            <JobLine job={job} provider={provider} />
          </Detail>
        )}
        {credentials !== null && (
          <Detail
            icon={<LockIcon boxSize={4} />}
            label={t('sources.grantedBy', { company: provider.company })}
            wide
          >
            <Wrap spacing={1.5} mt={1} data-testid="granted-scopes">
              {credentials.granted_scopes.map((scope) => (
                <Code key={scope} fontSize="xs" wordBreak="break-all" borderRadius="md" px={1.5}>
                  {scope}
                </Code>
              ))}
            </Wrap>
          </Detail>
        )}
      </SimpleGrid>

      {credentials !== null && (
        <Alert status="warning" borderRadius="lg" fontSize="sm">
          <AlertIcon />
          <AlertDescription>{t('sources.reachWarning', { reach: provider.reach })}</AlertDescription>
        </Alert>
      )}

      <Flex gap={2} wrap="wrap" align="center">
        {canManage && credentials === null && (
          <Button
            size="sm"
            variant="primary"
            leftIcon={<KeyIcon boxSize={4} />}
            isLoading={oauthState.isLoading}
            onClick={() => void connect()}
          >
            {t('sources.connect', { account: provider.account })}
          </Button>
        )}
        {canRunSync && (
          <Button
            size="sm"
            variant="primary"
            leftIcon={<SyncIcon boxSize={4} />}
            isLoading={syncState.isLoading}
            isDisabled={syncing}
            onClick={() => void sync('incremental')}
          >
            {t('sources.syncNow')}
          </Button>
        )}
        {canManage && connected && (
          <Button
            size="sm"
            variant="secondary"
            leftIcon={<FolderIcon boxSize={4} />}
            aria-expanded={picking}
            onClick={() => {
              setPicking((value) => !value);
            }}
          >
            {picking
              ? t('sources.closeFolders')
              : source.folder === null
                ? t('sources.chooseFolder')
                : t('sources.changeFolder')}
          </Button>
        )}
        {hasMore && (
          <Menu placement="bottom-end" isLazy>
            <MenuButton
              as={IconButton}
              aria-label={t('sources.moreActions', { name: source.name })}
              icon={<MoreIcon boxSize={5} />}
              size="sm"
              variant="secondary"
            />
            <MenuList>
              {canRunSync && (
                <MenuItem
                  icon={<RefreshIcon boxSize={4} />}
                  isDisabled={syncing || syncState.isLoading}
                  onClick={() => void sync('reconciliation')}
                >
                  {t('sources.fullCheck')}
                </MenuItem>
              )}
              {canManage && credentials !== null && (
                <MenuItem
                  icon={<LockIcon boxSize={4} />}
                  isDisabled={validateState.isLoading}
                  onClick={() => void validateSource(source.id)}
                >
                  {t('sources.check')}
                </MenuItem>
              )}
              {canManage && credentials !== null && (
                <MenuItem
                  icon={<KeyIcon boxSize={4} />}
                  isDisabled={oauthState.isLoading}
                  onClick={() => void connect()}
                >
                  {t('sources.reconnect')}
                </MenuItem>
              )}
            </MenuList>
          </Menu>
        )}
        <Spacer />
        {canManage && credentials !== null && (
          <ConfirmButton
            label={t('sources.disconnect')}
            confirmLabel={t('sources.disconnectConfirm')}
            isLoading={disconnectState.isLoading}
            onConfirm={() => void disconnectSource({ kbId, id: source.id })}
          />
        )}
        {canManage && (
          <ConfirmButton
            label={t('sources.delete')}
            confirmLabel={t('sources.deleteConfirm')}
            isLoading={deleteState.isLoading}
            onConfirm={() => void deleteSource({ kbId, id: source.id })}
          />
        )}
      </Flex>

      {picking && (
        <FolderPicker
          source={source}
          onChosen={() => {
            setPicking(false);
            refetch();
          }}
        />
      )}
      {validateState.data !== undefined && (
        <ValidationNotice result={validateState.data} provider={provider} />
      )}
      {disconnectState.isSuccess && provider.type === 'microsoft_365' && (
        <Alert status="info" borderRadius="md" fontSize="sm" data-testid="revoke-hint">
          <AlertIcon />
          <AlertDescription>{t('sources.revokeHint')}</AlertDescription>
        </Alert>
      )}
      {canManage && codeStart !== null && (
        <CodeEntry
          key={codeStart.run}
          source={source}
          provider={provider}
          start={codeStart}
          onConnected={() => {
            setCodeStart(null);
            setCodeConnected(true);
          }}
          onCancel={() => {
            setCodeStart(null);
          }}
        />
      )}
      {codeConnected && credentials !== null && (
        <Alert status="success" borderRadius="md" data-testid="oauth-notice">
          <AlertIcon />
          <AlertDescription>
            {t('sources.connectedNamed', { name: source.name })} {t('sources.connectedNext')}
          </AlertDescription>
        </Alert>
      )}
      <ErrorNotice error={oauthState.error} provider={provider} />
      <ErrorNotice error={syncState.error} provider={provider} title={t('sources.syncNotStarted')} />
      <ErrorNotice error={validateState.error} provider={provider} />
      <ErrorNotice error={updateState.error} provider={provider} />
      <ErrorNotice error={disconnectState.error} provider={provider} />
      <ErrorNotice error={deleteState.error} provider={provider} />
    </Stack>
  );
}

/**
 * External sources of a knowledge base (ADR-020, ADR-021). Controls are shown by permission and KB access only for
 * convenience: the backend checks both on every request.
 */
export function SourcesCard({ kbId, canManageKb }: { kbId: string; canManageKb: boolean }) {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.dataSourcesManage) && canManageKb;
  const canSync = useHasPermission(PERMISSIONS.dataSourcesSync) && canManageKb;
  const canReadJobs = useHasPermission(PERMISSIONS.jobsRead);
  const sources = useListSourcesQuery({ kbId });
  const external = (sources.data?.items ?? []).filter((source) => source.type !== 'upload');

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('sources.title')}</Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={4}>
          {/* After the list: the notice names the source and its provider. */}
          {!sources.isLoading && <OAuthNotice sources={external} />}
          {sources.isLoading && <PageSpinner />}
          {sources.isError && (
            <ErrorNotice
              error={sources.error}
              provider={providerOf('google_drive', t)}
              title={t('sources.loadFailed')}
            />
          )}
          {sources.data !== undefined && external.length === 0 && (
            <Flex align="center" gap={3} color="fg.subtle">
              <CloudIcon boxSize={6} />
              <Text>{t('sources.empty')}</Text>
            </Flex>
          )}
          {external.map((source) => (
            <SourceItem
              key={source.id}
              source={source}
              canManage={canManage}
              canSync={canSync}
              canReadJobs={canReadJobs}
            />
          ))}
          {canManage && (
            <>
              <Divider />
              <AddSourceForm kbId={kbId} />
            </>
          )}
        </Stack>
      </CardBody>
    </Card>
  );
}

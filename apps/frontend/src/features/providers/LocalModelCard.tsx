import {
  Alert,
  AlertDescription,
  AlertDialog,
  AlertDialogBody,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogOverlay,
  AlertIcon,
  AlertTitle,
  Badge,
  Box,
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
  NumberInput,
  NumberInputField,
  Progress,
  SimpleGrid,
  Stack,
  Switch,
  Text,
} from '@chakra-ui/react';
import { useRef, useState, type FormEvent } from 'react';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { ActionRow } from '../../shared/components/layout';
import { formatBytes } from '../knowledge/format';
import {
  useCancelLocalModelDownloadMutation,
  useChooseEmbeddingProviderMutation,
  useDeleteLocalModelMutation,
  useDownloadLocalModelMutation,
  useLoadLocalModelMutation,
  useTestLocalModelMutation,
  useUnloadLocalModelMutation,
  useUpdateLocalModelSettingsMutation,
  type InstallationStatus,
  type LocalModel,
  type RuntimeStatus,
} from './localModelApi';

const COMPOSE_PROFILE = '--profile local-embeddings';
const DEFAULT_IDLE_MINUTES = 10;

const INSTALL_COLORS: Record<InstallationStatus, string> = {
  not_downloaded: 'gray',
  downloading: 'blue',
  verifying: 'blue',
  installed: 'green',
  deleting: 'orange',
  error: 'red',
};
const RUNTIME_COLORS: Record<RuntimeStatus, string> = {
  unloaded: 'gray',
  loading: 'blue',
  ready: 'green',
  unloading: 'orange',
  error: 'red',
};

function StatusLine({ label, color, value }: { label: string; color: string; value: string }) {
  return (
    <HStack>
      <Text color="fg.subtle">{label}</Text>
      <Badge colorScheme={color}>{value}</Badge>
    </HStack>
  );
}

function DeleteDialog({
  isOpen,
  size,
  isLoading,
  onClose,
  onConfirm,
}: {
  isOpen: boolean;
  size: string;
  isLoading: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const { t } = useI18n();
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <AlertDialog isOpen={isOpen} leastDestructiveRef={cancel} onClose={onClose} isCentered>
      <AlertDialogOverlay>
        <AlertDialogContent>
          <AlertDialogHeader fontSize="lg">{`${t('localModel.delete')}: BGE-M3`}</AlertDialogHeader>
          <AlertDialogBody>{t('localModel.deleteText', { size })}</AlertDialogBody>
          <AlertDialogFooter gap={3}>
            <Button ref={cancel} variant="ghost" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button variant="dangerSolid" isLoading={isLoading} onClick={onConfirm}>
              {t('common.delete')}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialogOverlay>
    </AlertDialog>
  );
}

/** Batch size, the longest text and when the model leaves the memory. */
function InferenceSettings({ model }: { model: LocalModel }) {
  const { t, lookup } = useI18n();
  const [update, { isLoading, isSuccess, error }] = useUpdateLocalModelSettingsMutation();
  const [batchSize, setBatchSize] = useState(String(model.batch_size));
  const [maxTokens, setMaxTokens] = useState(String(model.max_tokens));
  const [autoUnload, setAutoUnload] = useState(model.auto_unload_timeout > 0);
  const [minutes, setMinutes] = useState(
    String(model.auto_unload_timeout > 0 ? model.auto_unload_timeout / 60 : DEFAULT_IDLE_MINUTES),
  );
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    void update({
      batch_size: Number(batchSize),
      max_tokens: Number(maxTokens),
      ...(model.auto_unload_managed
        ? {}
        : { auto_unload_timeout: autoUnload ? Math.round(Number(minutes) * 60) : 0 }),
    });
  };

  return (
    <form onSubmit={onSubmit} noValidate aria-label={t('provider.settings')}>
      <Stack spacing={4}>
        <Heading as="h3" size="sm">
          {t('provider.settings')}
        </Heading>
        <SimpleGrid columns={{ base: 1, md: 2 }} spacing={4}>
          <FormControl isInvalid={fields.batch_size !== undefined}>
            <FormLabel>{t('localModel.batchSize')}</FormLabel>
            <NumberInput min={1} max={16} value={batchSize} onChange={setBatchSize}>
              <NumberInputField />
            </NumberInput>
            <FormErrorMessage>{fields.batch_size}</FormErrorMessage>
          </FormControl>
          <FormControl isInvalid={fields.max_tokens !== undefined}>
            <FormLabel>{t('localModel.maxTokens')}</FormLabel>
            <NumberInput min={512} max={model.max_sequence_length} value={maxTokens} onChange={setMaxTokens}>
              <NumberInputField />
            </NumberInput>
            <FormErrorMessage>{fields.max_tokens}</FormErrorMessage>
          </FormControl>
        </SimpleGrid>
        <Switch
          isChecked={autoUnload}
          isDisabled={model.auto_unload_managed}
          onChange={(event) => {
            setAutoUnload(event.target.checked);
          }}
        >
          {t('localModel.autoUnload')}
        </Switch>
        {autoUnload && (
          <FormControl
            isInvalid={fields.auto_unload_timeout !== undefined}
            isDisabled={model.auto_unload_managed}
            maxW="xs"
          >
            <FormLabel>{t('localModel.idleMinutes')}</FormLabel>
            <NumberInput min={0.5} max={1440} value={minutes} onChange={setMinutes}>
              <NumberInputField />
            </NumberInput>
            <FormErrorMessage>{fields.auto_unload_timeout}</FormErrorMessage>
          </FormControl>
        )}
        {model.auto_unload_managed && (
          <Text fontSize="sm" color="fg.subtle">
            {t('localModel.managed', { variable: 'MODEL_AUTO_UNLOAD_TIMEOUT' })}
          </Text>
        )}
        {apiError !== undefined && Object.keys(fields).length === 0 && (
          <ApiErrorAlert error={apiError} title={t('common.notSaved')} />
        )}
        {isSuccess && (
          <Alert status="success" borderRadius="md">
            <AlertIcon />
            <AlertDescription>{t('common.saved')}</AlertDescription>
          </Alert>
        )}
        <Button type="submit" size="sm" alignSelf="flex-start" isLoading={isLoading}>
          {t('common.save')}
        </Button>
      </Stack>
    </form>
  );
}

/** The local model: its files and its place in memory are two separate states (ADR-043 §5). */
export function LocalModelCard({ model, canManage }: { model: LocalModel; canManage: boolean }) {
  const i18n = useI18n();
  const { t, lookup, formatNumber, formatDateTime } = i18n;
  const [choose, choosing] = useChooseEmbeddingProviderMutation();
  const [download, downloading] = useDownloadLocalModelMutation();
  const [cancel, cancelling] = useCancelLocalModelDownloadMutation();
  const [load, loading] = useLoadLocalModelMutation();
  const [unload, unloading] = useUnloadLocalModelMutation();
  const [test, testing] = useTestLocalModelMutation();
  const [remove, removing] = useDeleteLocalModelMutation();
  const [confirming, setConfirming] = useState(false);
  const states = [choosing, downloading, cancelling, loading, unloading, testing, removing];
  const failed = states.find((state) => state.isError)?.error;
  const size = formatBytes(model.download_size, i18n);
  const status = model.installation_status;
  const installed = status === 'installed';
  const working = status === 'downloading' || status === 'verifying';
  const reason = (code: string) =>
    lookup(`localModelError.${code}`) ?? t('localModelError.unknown', { code });
  // One failure at a time: a new action clears what the previous one reported.
  const run = (action: () => unknown) => {
    for (const state of states) state.reset();
    action();
  };

  return (
    <Card data-testid="local-model">
      <CardHeader pb={0}>
        <HStack wrap="wrap">
          <Heading as="h2" size="md">
            {model.name}
          </Heading>
          <Badge colorScheme={model.is_active ? 'green' : 'gray'} data-testid="local-model-active">
            {model.is_active ? t('localModel.active') : t('localModel.inactive')}
          </Badge>
        </HStack>
      </CardHeader>
      <CardBody>
        <Stack spacing={5}>
          <Stack spacing={1}>
            <Text>{t('localModel.description')}</Text>
            <Text fontSize="sm" color="fg.subtle">
              {t('localModel.facts', {
                size,
                dimensions: model.dimensions,
                languages: model.languages,
                license: model.license,
              })}
            </Text>
          </Stack>
          <Stack spacing={2} aria-live="polite">
            <StatusLine
              label={t('localModel.files')}
              color={INSTALL_COLORS[status]}
              value={t(`installationStatus.${status}`)}
            />
            {model.runtime_status !== null && installed && (
              <StatusLine
                label={t('localModel.memory')}
                color={RUNTIME_COLORS[model.runtime_status]}
                value={t(`runtimeStatus.${model.runtime_status}`)}
              />
            )}
            {model.memory_usage !== null && (
              <Text fontSize="sm" color="fg.subtle">
                {t('localModel.memoryUsage', { size: formatBytes(model.memory_usage, i18n) })}
              </Text>
            )}
            {installed && model.last_used_at !== null && (
              <Text fontSize="sm" color="fg.subtle">
                {t('localModel.lastUsed', { date: formatDateTime(model.last_used_at) })}
              </Text>
            )}
          </Stack>
          {!model.service_available && (
            <Alert status="info" alignItems="flex-start" data-testid="local-model-service-off">
              <AlertIcon />
              <Box minW={0}>
                <AlertTitle>{t('localModelError.runtime_unavailable')}</AlertTitle>
                <AlertDescription display="block">
                  <Text>{t('localModel.serviceOff')}</Text>
                  <Code mt={2}>{COMPOSE_PROFILE}</Code>
                </AlertDescription>
              </Box>
            </Alert>
          )}
          {working && (
            <Stack spacing={2}>
              <Progress
                value={model.progress_percent}
                isIndeterminate={status === 'verifying'}
                size="sm"
                borderRadius="full"
                aria-label={t(`installationStatus.${status}`)}
              />
              <Text fontSize="sm">
                {`${formatBytes(model.downloaded_bytes, i18n)} / ${size} · ${formatNumber(model.progress_percent / 100, { style: 'percent' })}`}
              </Text>
            </Stack>
          )}
          {status === 'error' && model.error !== null && (
            <Alert status="error" alignItems="flex-start">
              <AlertIcon />
              <Box>
                <AlertTitle>{t('installationStatus.error')}</AlertTitle>
                <AlertDescription>{reason(model.error)}</AlertDescription>
              </Box>
            </Alert>
          )}
          {installed && model.runtime_error !== null && (
            <Alert status="error" alignItems="flex-start">
              <AlertIcon />
              <Box>
                <AlertTitle>{t('runtimeStatus.error')}</AlertTitle>
                <AlertDescription>{reason(model.runtime_error)}</AlertDescription>
              </Box>
            </Alert>
          )}
          {!model.is_loaded && status !== 'deleting' && (
            <Text fontSize="sm" color="fg.subtle">
              {t('localModel.requirements')}
            </Text>
          )}
          {canManage && (
            <ActionRow>
              {(status === 'not_downloaded' || status === 'error') && (
                <Button
                  variant="primary"
                  isLoading={downloading.isLoading}
                  isDisabled={!model.service_available}
                  onClick={() => {
                    run(() => download(undefined));
                  }}
                >
                  {t('localModel.download')}
                </Button>
              )}
              {working && (
                <Button
                  isLoading={cancelling.isLoading}
                  onClick={() => {
                    run(() => cancel(undefined));
                  }}
                >
                  {t('common.cancel')}
                </Button>
              )}
              {installed && !model.is_default && (
                <Button
                  variant="primary"
                  isLoading={choosing.isLoading}
                  onClick={() => {
                    run(() => choose({ provider: 'bge-m3' }));
                  }}
                >
                  {t('embeddingModels.use')}
                </Button>
              )}
              {installed && model.is_default && (
                <Button
                  isLoading={choosing.isLoading}
                  onClick={() => {
                    run(() => choose({ embedding_profile_id: null }));
                  }}
                >
                  {t('embeddingModels.stopUsing')}
                </Button>
              )}
              {installed && !model.is_loaded && model.runtime_status !== 'unloading' && (
                <Button
                  isLoading={loading.isLoading || model.runtime_status === 'loading'}
                  isDisabled={!model.service_available}
                  onClick={() => {
                    run(() => load(undefined));
                  }}
                >
                  {t('localModel.load')}
                </Button>
              )}
              {installed && (model.is_loaded || model.runtime_status === 'unloading') && (
                <Button
                  isLoading={unloading.isLoading || model.runtime_status === 'unloading'}
                  onClick={() => {
                    run(() => unload(undefined));
                  }}
                >
                  {t('localModel.unload')}
                </Button>
              )}
              {installed && (
                <Button
                  isLoading={testing.isLoading}
                  isDisabled={!model.service_available}
                  onClick={() => {
                    run(() => test(undefined));
                  }}
                >
                  {t('profiles.test')}
                </Button>
              )}
              {installed && (
                <Button
                  variant="danger"
                  isDisabled={model.is_active || model.migrating}
                  onClick={() => {
                    setConfirming(true);
                  }}
                >
                  {t('localModel.delete')}
                </Button>
              )}
            </ActionRow>
          )}
          {canManage && installed && (model.is_active || model.migrating) && (
            <Text fontSize="sm" color="fg.subtle">
              {t('localModel.deleteInUse')}
            </Text>
          )}
          {testing.data !== undefined && (
            <Alert
              status={testing.data.status === 'ok' ? 'success' : 'error'}
              alignItems="flex-start"
              data-testid="local-model-test"
            >
              <AlertIcon />
              <AlertDescription>
                {testing.data.status === 'ok'
                  ? t('localModel.testOk', {
                      dimensions: testing.data.dimensions ?? '',
                      seconds: formatNumber(testing.data.latency_ms / 1000, { maximumFractionDigits: 1 }),
                    })
                  : reason(testing.data.error ?? '—')}
              </AlertDescription>
            </Alert>
          )}
          {failed !== undefined && <ApiErrorAlert error={toApiError(failed)} title={t('common.notDone')} />}
          {canManage && installed && <InferenceSettings model={model} />}
        </Stack>
        <DeleteDialog
          isOpen={confirming}
          size={size}
          isLoading={removing.isLoading}
          onClose={() => {
            setConfirming(false);
          }}
          onConfirm={() => {
            run(() =>
              remove(undefined).then(() => {
                setConfirming(false);
              }),
            );
          }}
        />
      </CardBody>
    </Card>
  );
}

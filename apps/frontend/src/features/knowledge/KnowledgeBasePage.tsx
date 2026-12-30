import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  CardHeader,
  FormControl,
  FormHelperText,
  FormLabel,
  Heading,
  HStack,
  List,
  ListItem,
  Stack,
  Tab,
  Table,
  TabList,
  TabPanel,
  TabPanels,
  Tabs,
  TableContainer,
  Tbody,
  Td,
  Text,
  Th,
  Thead,
  Tr,
} from '@chakra-ui/react';
import type { SerializedError } from '@reduxjs/toolkit';
import type { FetchBaseQueryError } from '@reduxjs/toolkit/query';
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useParams, useSearchParams } from 'react-router';

import { toApiError } from '../../shared/api/errors';
import { fieldErrorMessage, messageFor } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { FileDropzone } from '../../shared/components/FileDropzone';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { PageHeader } from '../../shared/components/layout';
import { ConfirmButton, Pager } from '../admin/components';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { SourcesCard } from '../sources/SourcesCard';
import { useCursorPager, type CursorPager } from '../admin/useCursorPager';
import { useI18n } from '../../i18n/context';
import { AccessBadge, DocumentStatusBadge, IndexingSummary } from './components';
import { EmbeddingModelCard } from './EmbeddingModelCard';
import { formatBytes, ingestionErrorMessage } from './format';
import { KnowledgeBaseAccessCard, KnowledgeBaseSettingsCard } from './KnowledgeBaseSettings';
import { SearchCard } from './SearchCard';
import {
  isInProgress,
  useDeleteDocumentMutation,
  useGetKnowledgeBaseQuery,
  useListDocumentsQuery,
  useReindexDocumentMutation,
  useUploadDocumentMutation,
  type KbDocument,
} from './knowledgeApi';
import type { Page } from '../admin/adminApi';

/** While documents are in the pipeline the list and the counters refresh on their own. */
export const POLL_INTERVAL_MS = 3000;
const ACCEPT = '.pdf,.docx,.xlsx,.txt,.csv,.md,.markdown';

interface UploadFailure {
  filename: string;
  message: string;
}

function UploadCard({ kbId }: { kbId: string }) {
  const i18n = useI18n();
  const { t, lookup } = i18n;
  const [uploadDocument] = useUploadDocumentMutation();
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [uploaded, setUploaded] = useState(0);
  const [failures, setFailures] = useState<UploadFailure[]>([]);

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setUploaded(0);
    setFailures([]);
    // One request per file, one after another: the per-user rate limit and the size check apply per file.
    for (const file of files) {
      try {
        await uploadDocument({ kbId, file }).unwrap();
        setUploaded((count) => count + 1);
      } catch (error) {
        const apiError = toApiError(error as FetchBaseQueryError | SerializedError);
        // A field error (empty file) carries the precise reason; other errors map by code.
        const field = apiError.fieldErrors?.[0];
        const message = field !== undefined ? fieldErrorMessage(field, lookup) : messageFor(apiError, lookup);
        setFailures((list) => [...list, { filename: file.name, message }]);
      }
    }
    setBusy(false);
    setFiles([]);
  };

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('upload.title')}</Heading>
      </CardHeader>
      <CardBody>
        <form onSubmit={(event) => void onSubmit(event)} noValidate>
          <Stack spacing={4}>
            <FormControl>
              <FormLabel>{t('upload.files')}</FormLabel>
              <FileDropzone
                files={files}
                onChange={setFiles}
                multiple
                accept={ACCEPT}
                isDisabled={busy}
                formatSize={(bytes) => formatBytes(bytes, i18n)}
              />
              <FormHelperText>{t('upload.hint')}</FormHelperText>
            </FormControl>
            {uploaded > 0 && !busy && (
              <Alert status="success" borderRadius="md">
                <AlertIcon />
                <AlertDescription>{t('upload.queued', { count: uploaded })}</AlertDescription>
              </Alert>
            )}
            {failures.length > 0 && (
              <Alert status="error" borderRadius="md" alignItems="flex-start" data-testid="upload-failures">
                <AlertIcon />
                <List spacing={1}>
                  {failures.map((failure, index) => (
                    <ListItem key={`${failure.filename}-${String(index)}`}>
                      <Text as="span" fontWeight="medium">
                        {failure.filename}
                      </Text>
                      : {failure.message}
                    </ListItem>
                  ))}
                </List>
              </Alert>
            )}
            <Button
              type="submit"
              colorScheme="brand"
              alignSelf="flex-start"
              isLoading={busy}
              isDisabled={files.length === 0}
            >
              {t('upload.submit')}
            </Button>
          </Stack>
        </form>
      </CardBody>
    </Card>
  );
}

function DocumentRow({
  document,
  kbId,
  canManage,
}: {
  document: KbDocument;
  kbId: string;
  canManage: boolean;
}) {
  const i18n = useI18n();
  const { t, lookup, formatDateTime } = i18n;
  const [deleteDocument, deleteState] = useDeleteDocumentMutation();
  const [reindexDocument, reindexState] = useReindexDocumentMutation();
  const version = document.latest_version;
  const errorCode = document.processing_status === 'failed' ? version?.error_code : null;
  const actionError = deleteState.error ?? reindexState.error;
  const apiError = actionError === undefined ? undefined : toApiError(actionError);

  return (
    <>
      <Tr>
        <Td whiteSpace="normal" wordBreak="break-word">
          {document.filename}
        </Td>
        <Td>
          <DocumentStatusBadge status={document.processing_status} />
          {errorCode != null && (
            <Text fontSize="sm" color="status.danger" whiteSpace="normal">
              {ingestionErrorMessage(errorCode, lookup)}
            </Text>
          )}
        </Td>
        <Td isNumeric>{version !== null ? formatBytes(version.size_bytes, i18n) : '—'}</Td>
        <Td>{formatDateTime(document.created_at)}</Td>
        {canManage && (
          <Td>
            <HStack>
              {!isInProgress(document.processing_status) && (
                <Button
                  size="sm"
                  variant="outline"
                  isLoading={reindexState.isLoading}
                  onClick={() => void reindexDocument({ kbId, id: document.id })}
                >
                  {t('docs.reindex')}
                </Button>
              )}
              <ConfirmButton
                label={t('common.delete')}
                confirmLabel={t('docs.deleteConfirm')}
                isLoading={deleteState.isLoading}
                onConfirm={() => void deleteDocument({ kbId, id: document.id })}
              />
            </HStack>
          </Td>
        )}
      </Tr>
      {apiError !== undefined && (
        <Tr>
          <Td colSpan={canManage ? 5 : 4} whiteSpace="normal">
            <ApiErrorAlert error={apiError} title={t('common.notDone')} />
          </Td>
        </Tr>
      )}
    </>
  );
}

function DocumentsCard({
  kbId,
  canManage,
  pager,
  documents,
}: {
  kbId: string;
  canManage: boolean;
  pager: CursorPager;
  documents: {
    data?: Page<KbDocument> | undefined;
    isLoading: boolean;
    isError: boolean;
    error?: FetchBaseQueryError | SerializedError | undefined;
  };
}) {
  const { t } = useI18n();
  const items = documents.data?.items ?? [];

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading size="md">{t('docs.title')}</Heading>
      </CardHeader>
      <CardBody>
        {documents.isLoading && <PageSpinner />}
        {documents.isError && (
          <ApiErrorAlert error={toApiError(documents.error)} title={t('docs.loadFailed')} />
        )}
        {documents.data !== undefined && (
          <Stack spacing={4}>
            {items.length === 0 ? (
              <Text color="fg.subtle">{t('docs.empty')}</Text>
            ) : (
              <TableContainer>
                <Table size="sm">
                  <Thead>
                    <Tr>
                      <Th>{t('docs.file')}</Th>
                      <Th>{t('docs.status')}</Th>
                      <Th isNumeric>{t('docs.size')}</Th>
                      <Th>{t('docs.uploaded')}</Th>
                      {canManage && <Th />}
                    </Tr>
                  </Thead>
                  <Tbody>
                    {items.map((document) => (
                      <DocumentRow key={document.id} document={document} kbId={kbId} canManage={canManage} />
                    ))}
                  </Tbody>
                </Table>
              </TableContainer>
            )}
            <Pager pager={pager} nextCursor={documents.data.next_cursor} />
          </Stack>
        )}
      </CardBody>
    </Card>
  );
}

/** The sections of a knowledge base page, kept in `?tab=` so a link or a reload opens the same one. */
type KbTab = 'documents' | 'search' | 'sources' | 'settings' | 'access';

export function KnowledgeBasePage() {
  const { t } = useI18n();
  const { kbId = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabList = useRef<HTMLDivElement>(null);
  const tabParam = searchParams.get('tab');
  const pager = useCursorPager();
  const canReadSources = useHasPermission(PERMISSIONS.dataSourcesRead);
  const canManageAll = useHasPermission(PERMISSIONS.knowledgeBasesManage);
  const canReadProfiles = useHasPermission(PERMISSIONS.providersRead);
  const canChangeModel = canManageAll && canReadProfiles;
  // The previous result decides whether to keep polling: stop once nothing is queued or processing.
  const [polling, setPolling] = useState(false);
  const pollingOptions = { pollingInterval: polling ? POLL_INTERVAL_MS : 0, skipPollingIfUnfocused: true };
  const kb = useGetKnowledgeBaseQuery(kbId, pollingOptions);
  const documents = useListDocumentsQuery(
    { kbId, ...(pager.cursor !== undefined ? { cursor: pager.cursor } : {}) },
    { ...pollingOptions, skip: kb.data === undefined },
  );
  const inProgress = (documents.data?.items ?? []).some((document) =>
    isInProgress(document.processing_status),
  );
  if (inProgress !== polling) setPolling(inProgress);

  const loaded = kb.data !== undefined;
  // On a narrow screen the tabs scroll sideways: keep the open one in view (a link may open any of them).
  useEffect(() => {
    // Chakra marks the selected tab after its own effects: look a frame later.
    const frame = requestAnimationFrame(() => {
      const selected = tabList.current?.querySelector('[aria-selected="true"]');
      // Not every environment implements scrollIntoView (jsdom in tests does not).
      const scroll = (selected as Partial<HTMLElement> | null | undefined)?.scrollIntoView;
      if (selected instanceof HTMLElement && typeof scroll === 'function') {
        selected.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
    });
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [tabParam, loaded]);

  if (kb.isLoading) return <PageSpinner />;
  if (kb.isError || kb.data === undefined) {
    return (
      <Stack spacing={4}>
        <ApiErrorAlert error={toApiError(kb.error)} title={t('kb.unavailable')} />
      </Stack>
    );
  }
  // Only for showing controls: the backend checks access to the knowledge base on every request.
  const canManage = kb.data.my_access_level === 'manage';

  const tabs: { id: KbTab; label: string; panel: ReactNode }[] = [
    {
      id: 'documents',
      label: t('docs.title'),
      panel: (
        <Stack spacing={6}>
          {canManage && <UploadCard kbId={kbId} />}
          <DocumentsCard kbId={kbId} canManage={canManage} pager={pager} documents={documents} />
        </Stack>
      ),
    },
    { id: 'search', label: t('search.title'), panel: <SearchCard kbId={kbId} /> },
    ...(canReadSources
      ? [
          {
            id: 'sources' as const,
            label: t('sources.title'),
            panel: <SourcesCard kbId={kbId} canManageKb={canManage} />,
          },
        ]
      : []),
    ...(canManage
      ? [
          {
            id: 'settings' as const,
            label: t('kbSettings.title'),
            panel: (
              <Stack spacing={6}>
                {canChangeModel && <EmbeddingModelCard kb={kb.data} />}
                <KnowledgeBaseSettingsCard kb={kb.data} />
              </Stack>
            ),
          },
          { id: 'access' as const, label: t('kb.access'), panel: <KnowledgeBaseAccessCard kbId={kbId} /> },
        ]
      : []),
  ];
  // The OAuth redirect of a data source lands on this page: open its tab.
  const requested = searchParams.get('tab') ?? (searchParams.has('oauth') ? 'sources' : null);
  const index = Math.max(
    0,
    tabs.findIndex((tab) => tab.id === requested),
  );

  return (
    <Stack spacing={6}>
      <PageHeader
        title={kb.data.name}
        badge={<AccessBadge level={kb.data.my_access_level} />}
        description={kb.data.description ?? undefined}
      >
        <IndexingSummary indexing={kb.data.indexing} />
      </PageHeader>
      <Tabs
        index={index}
        onChange={(next) => {
          const id = tabs[next]?.id ?? 'documents';
          setSearchParams(
            (params) => {
              if (id === 'documents') params.delete('tab');
              else params.set('tab', id);
              return params;
            },
            { replace: true },
          );
        }}
        isLazy
        lazyBehavior="keepMounted"
      >
        <TabList ref={tabList} overflowX="auto" overflowY="hidden" sx={{ scrollbarWidth: 'none' }}>
          {tabs.map((tab) => (
            <Tab key={tab.id} whiteSpace="nowrap" flexShrink={0}>
              {tab.label}
            </Tab>
          ))}
        </TabList>
        <TabPanels>
          {tabs.map((tab) => (
            <TabPanel key={tab.id} px={0} pt={6}>
              {tab.panel}
            </TabPanel>
          ))}
        </TabPanels>
      </Tabs>
    </Stack>
  );
}

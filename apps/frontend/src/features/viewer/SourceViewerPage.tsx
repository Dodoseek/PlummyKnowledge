import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Box,
  Button,
  Heading,
  HStack,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useNavigate, useParams, useSearchParams } from 'react-router';

import { useI18n, type Translate } from '../../i18n/context';
import { config } from '../../shared/config/env';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { ArrowBackIcon, OpenInNewIcon } from '../../shared/components/icons';
import { useViewSourceQuery, type SourceAddress, type SourceView } from '../chat/chatApi';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function place(chunk: SourceView['chunk'], t: Translate): string | null {
  const pages =
    chunk.page_start === null
      ? null
      : chunk.page_end !== null && chunk.page_end !== chunk.page_start
        ? t('place.pages', { pages: `${String(chunk.page_start)}–${String(chunk.page_end)}` })
        : t('place.page', { page: chunk.page_start });
  const rows =
    chunk.row_start === null
      ? null
      : chunk.row_end !== null && chunk.row_end !== chunk.row_start
        ? t('place.rows', { rows: `${String(chunk.row_start)}–${String(chunk.row_end)}` })
        : t('place.row', { row: chunk.row_start });
  const parts = [
    chunk.section_path.length > 0 ? chunk.section_path.join(' › ') : null,
    pages,
    chunk.sheet_name !== null ? t('place.sheet', { sheet: chunk.sheet_name }) : null,
    rows,
  ].filter((part): part is string => part !== null);
  return parts.length > 0 ? parts.join(' · ') : null;
}

/**
 * The original PDF in the browser's own viewer, at the cited page (ADR-032). A new tab without opener or
 * referrer; the backend serves it in a sandbox with a unique origin and checks access again.
 */
function originalUrl(view: SourceView): string {
  const file = `${config.apiBaseUrl}/documents/${view.document.id}/versions/${view.version.id}/file`;
  return view.chunk.page_start === null ? file : `${file}#page=${String(view.chunk.page_start)}`;
}

/** Document text is untrusted: always rendered as plain text, never as HTML or Markdown. */
function Passage({ text, cited = false }: { text: string; cited?: boolean }) {
  return (
    <Box
      as="section"
      whiteSpace="pre-wrap"
      wordBreak="break-word"
      fontSize="sm"
      px={4}
      py={3}
      borderRadius="md"
      borderStartWidth={cited ? '4px' : '0'}
      borderColor="brand.500"
      {...(cited ? { bg: 'bg.highlight' } : { color: 'fg.muted' })}
      data-testid={cited ? 'cited-passage' : 'context-passage'}
    >
      {text}
    </Box>
  );
}

/**
 * The cited passage with two neighbours on each side (API_CONTRACTS.md §2.11). The backend checks access to
 * the document on every request, so a citation seen earlier opens only while access lasts. Used by the viewer
 * page and by the source panel of the chat.
 */
export function SourceContent({ documentId, versionId, chunkId }: SourceAddress) {
  const { t } = useI18n();
  const valid = [documentId, versionId, chunkId].every((id) => UUID.test(id));
  const view = useViewSourceQuery({ documentId, versionId, chunkId }, { skip: !valid });

  let body;
  if (!valid) {
    body = (
      <Alert status="warning" borderRadius="md">
        <AlertIcon />
        <AlertDescription>{t('viewer.incomplete')}</AlertDescription>
      </Alert>
    );
  } else if (view.isLoading) {
    body = <PageSpinner />;
  } else if (view.isError || view.data === undefined) {
    const error = toApiError(view.error);
    body =
      error.status === 404 ? (
        <Alert status="warning" borderRadius="md" data-testid="source-unavailable">
          <AlertIcon />
          <AlertDescription>{t('viewer.unavailable')}</AlertDescription>
        </Alert>
      ) : (
        <ApiErrorAlert error={error} title={t('viewer.openFailed')} />
      );
  } else {
    const { document, version, chunk, context } = view.data;
    const where = place(chunk, t);
    body = (
      <Stack spacing={4}>
        <Stack spacing={1}>
          <Heading size="md" wordBreak="break-all">
            {document.filename}
          </Heading>
          <HStack spacing={2} flexWrap="wrap">
            <Text fontSize="sm" color="fg.subtle">
              {t('viewer.version', { number: version.version_number })}
            </Text>
            {!version.is_current && (
              <Badge colorScheme="orange" data-testid="outdated-version">
                {t('viewer.outdated')}
              </Badge>
            )}
            {where !== null && (
              <Text fontSize="sm" color="fg.subtle">
                {where}
              </Text>
            )}
          </HStack>
          {version.original_viewable && (
            <Box>
              <Button
                as="a"
                href={originalUrl(view.data)}
                target="_blank"
                rel="noopener noreferrer"
                size="sm"
                variant="secondary"
                rightIcon={<OpenInNewIcon boxSize={4} />}
                data-testid="open-original"
              >
                {chunk.page_start === null
                  ? t('viewer.openPdf')
                  : t('viewer.openPdfAtPage', { page: chunk.page_start })}
              </Button>
            </Box>
          )}
        </Stack>
        <Stack spacing={2}>
          {context.before.map((text, index) => (
            <Passage key={`before-${index}`} text={text} />
          ))}
          <Passage text={chunk.content} cited />
          {context.after.map((text, index) => (
            <Passage key={`after-${index}`} text={text} />
          ))}
        </Stack>
      </Stack>
    );
  }

  return body;
}

/** The viewer page: a direct link to a cited passage (it also opens from the chat's source panel). */
export function SourceViewerPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const { documentId = '', versionId = '' } = useParams();
  const [searchParams] = useSearchParams();
  const chunkId = searchParams.get('chunk') ?? '';
  return (
    <Stack spacing={4}>
      <Box>
        <Button
          size="sm"
          variant="ghost"
          leftIcon={<ArrowBackIcon boxSize={4} />}
          onClick={() => {
            void navigate(-1);
          }}
        >
          {t('common.back')}
        </Button>
      </Box>
      <SourceContent documentId={documentId} versionId={versionId} chunkId={chunkId} />
    </Stack>
  );
}

import { Badge, Box, Button, Flex, IconButton, Skeleton, Stack, Text } from '@chakra-ui/react';
import type { ReactElement } from 'react';
import { useState } from 'react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import {
  ArrowUpwardFolderIcon,
  CheckIcon,
  ChevronRightIcon,
  FolderIcon,
  FolderSharedIcon,
  HomeIcon,
  LanIcon,
} from '../../shared/components/icons';
import { ErrorNotice } from './ErrorNotice';
import { providerOf } from './format';
import {
  useBrowseSourceQuery,
  useUpdateSourceMutation,
  type BrowseEntry,
  type DataSource,
} from './sourcesApi';

/** What an entry is, for the screen reader name of its row ("Shared drive: Sales"); a folder is just its name. */
const ENTRY_LABELS: Record<Exclude<BrowseEntry['kind'], 'folder'>, MessageKey> = {
  shared_drive: 'sources.entry.shared_drive',
  site: 'sources.entry.site',
  drive: 'sources.entry.drive',
};

/** The kind under the name, in the list. */
const ENTRY_KINDS: Record<Exclude<BrowseEntry['kind'], 'folder'>, MessageKey> = {
  shared_drive: 'sources.kind.shared_drive',
  site: 'sources.kind.site',
  drive: 'sources.kind.drive',
};

const ENTRY_ICONS: Record<BrowseEntry['kind'], ReactElement> = {
  folder: <FolderIcon boxSize={5} />,
  shared_drive: <FolderSharedIcon boxSize={5} />,
  drive: <FolderSharedIcon boxSize={5} />,
  site: <LanIcon boxSize={5} />,
};

function FolderRow({
  entry,
  current,
  isChoosing,
  onOpen,
  onChoose,
}: {
  entry: BrowseEntry;
  current: boolean;
  isChoosing: boolean;
  onOpen: () => void;
  onChoose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Flex
      as="li"
      align="center"
      gap={2}
      px={2}
      py={1}
      borderRadius="lg"
      bg={current ? 'bg.active' : 'transparent'}
      _hover={{ bg: current ? 'bg.active' : 'bg.hover' }}
      data-current={current || undefined}
    >
      <Button
        variant="unstyled"
        display="flex"
        flex="1"
        minW={0}
        h="auto"
        minH={10}
        justifyContent="flex-start"
        alignItems="center"
        gap={3}
        px={1}
        fontWeight={400}
        textAlign="start"
        aria-label={entry.kind === 'folder' ? entry.name : t(ENTRY_LABELS[entry.kind], { name: entry.name })}
        onClick={onOpen}
      >
        <Flex
          as="span"
          aria-hidden
          color={entry.kind === 'folder' ? 'fg.accent' : 'status.info'}
          flexShrink={0}
        >
          {ENTRY_ICONS[entry.kind]}
        </Flex>
        <Box as="span" flex="1" minW={0}>
          <Text as="span" display="block" noOfLines={1} fontWeight={current ? 700 : 400} title={entry.name}>
            {entry.name}
          </Text>
          {entry.kind !== 'folder' && (
            <Text as="span" display="block" fontSize="xs" color="fg.subtle">
              {t(ENTRY_KINDS[entry.kind])}
            </Text>
          )}
        </Box>
        <ChevronRightIcon aria-hidden boxSize={5} color="fg.subtle" flexShrink={0} />
      </Button>
      {current ? (
        <Badge colorScheme="purple" display="inline-flex" alignItems="center" gap={1} flexShrink={0}>
          <CheckIcon boxSize={3} />
          {t('sources.currentFolder')}
        </Badge>
      ) : (
        entry.kind !== 'site' && (
          <Button
            size="xs"
            variant="secondary"
            flexShrink={0}
            aria-label={t('sources.chooseNamed', { name: entry.name })}
            isLoading={isChoosing}
            onClick={onChoose}
          >
            {t('sources.choose')}
          </Button>
        )
      )}
    </Flex>
  );
}

function FolderPage({
  source,
  parentId,
  cursor,
  isLast,
  onMore,
  onOpen,
  onChoose,
  isChoosing,
}: {
  source: DataSource;
  parentId: string | undefined;
  cursor: string | undefined;
  isLast: boolean;
  onMore: (cursor: string) => void;
  onOpen: (entry: BrowseEntry) => void;
  onChoose: (entry: BrowseEntry) => void;
  isChoosing: boolean;
}) {
  const { t } = useI18n();
  const provider = providerOf(source.type, t);
  const page = useBrowseSourceQuery(
    {
      id: source.id,
      ...(parentId !== undefined ? { parentId } : {}),
      ...(cursor !== undefined ? { cursor } : {}),
    },
    { refetchOnMountOrArgChange: true },
  );
  if (page.isFetching && page.data === undefined) {
    return (
      <Stack spacing={2} px={2} py={1} data-testid="folder-loading">
        {[0, 1, 2].map((index) => (
          <Skeleton key={index} h={8} borderRadius="lg" />
        ))}
      </Stack>
    );
  }
  if (page.isError)
    return <ErrorNotice error={page.error} provider={provider} title={t('sources.listFailed')} />;
  const items = page.data?.items ?? [];
  const next = page.data?.next_cursor ?? null;
  return (
    <>
      {cursor === undefined && items.length === 0 && (
        <Flex direction="column" align="center" gap={2} py={6} color="fg.subtle">
          <FolderIcon boxSize={8} />
          <Text fontSize="sm">{t('sources.noFolders')}</Text>
        </Flex>
      )}
      {items.length > 0 && (
        <Box as="ul" listStyleType="none">
          {items.map((entry) => (
            <FolderRow
              key={entry.id}
              entry={entry}
              current={source.folder?.id === entry.id}
              isChoosing={isChoosing}
              onOpen={() => {
                onOpen(entry);
              }}
              onChoose={() => {
                onChoose(entry);
              }}
            />
          ))}
        </Box>
      )}
      {isLast && next !== null && (
        <Button
          size="sm"
          variant="ghost"
          alignSelf="flex-start"
          mx={2}
          onClick={() => {
            onMore(next);
          }}
        >
          {t('common.more')}
        </Button>
      )}
    </>
  );
}

/**
 * A folder browser of the source's account: breadcrumbs, a list of folders (a click opens one), "Choose" on each
 * and the folder in use marked. Shared drives, sites and libraries get their own icon and kind.
 */
export function FolderPicker({ source, onChosen }: { source: DataSource; onChosen: () => void }) {
  const { t } = useI18n();
  const [updateSource, updateState] = useUpdateSourceMutation();
  const provider = providerOf(source.type, t);
  // The folders opened so far and the extra pages of the open one ("More"): changing folder resets the pages.
  const [path, setPath] = useState<BrowseEntry[]>([]);
  const [cursors, setCursors] = useState<string[]>([]);
  const parent = path.at(-1);
  const goTo = (next: BrowseEntry[]) => {
    setPath(next);
    setCursors([]);
  };

  const choose = async (entry: BrowseEntry) => {
    try {
      await updateSource({ kbId: source.knowledge_base_id, id: source.id, folder_id: entry.id }).unwrap();
      onChosen();
    } catch {
      // Shown from the mutation state.
    }
  };
  const pages: (string | undefined)[] = [undefined, ...cursors];

  return (
    <Box
      borderWidth="1px"
      borderColor="border.subtle"
      borderRadius="xl"
      bg="bg.surface"
      overflow="hidden"
      data-testid="folder-picker"
    >
      <Flex
        align="center"
        gap={2}
        px={3}
        py={2}
        borderBottomWidth="1px"
        borderColor="border.subtle"
        bg="bg.sidebar"
      >
        <IconButton
          aria-label={t('sources.folderUp')}
          icon={<ArrowUpwardFolderIcon boxSize={5} />}
          size="sm"
          variant="ghost"
          isDisabled={parent === undefined}
          onClick={() => {
            goTo(path.slice(0, -1));
          }}
        />
        <Flex as="nav" aria-label={t('sources.folderPath')} flex="1" minW={0}>
          <Flex as="ol" listStyleType="none" align="center" wrap="wrap" gap={0.5} fontSize="sm">
            <Flex as="li" align="center">
              <Button
                size="xs"
                variant="ghost"
                leftIcon={<HomeIcon boxSize={4} />}
                aria-current={parent === undefined ? 'location' : undefined}
                fontWeight={parent === undefined ? 700 : 400}
                onClick={() => {
                  goTo([]);
                }}
              >
                {provider.root}
              </Button>
            </Flex>
            {path.map((entry, index) => {
              const last = index === path.length - 1;
              return (
                <Flex as="li" key={entry.id} align="center" gap={0.5} minW={0}>
                  <ChevronRightIcon aria-hidden boxSize={4} color="fg.subtle" />
                  <Button
                    size="xs"
                    variant="ghost"
                    aria-current={last ? 'location' : undefined}
                    fontWeight={last ? 700 : 400}
                    color={last ? 'fg.default' : 'fg.muted'}
                    maxW="14rem"
                    onClick={() => {
                      goTo(path.slice(0, index + 1));
                    }}
                  >
                    <Text as="span" noOfLines={1}>
                      {entry.name}
                    </Text>
                  </Button>
                </Flex>
              );
            })}
          </Flex>
        </Flex>
      </Flex>
      <Stack spacing={1} p={1.5} maxH="22rem" overflowY="auto">
        <ErrorNotice error={updateState.error} provider={provider} title={t('sources.folderNotSaved')} />
        {pages.map((cursor, index) => (
          <FolderPage
            key={`${parent?.id ?? 'root'}:${cursor ?? ''}`}
            source={source}
            parentId={parent?.id}
            cursor={cursor}
            isLast={index === pages.length - 1}
            onMore={(next) => {
              setCursors((list) => [...list, next]);
            }}
            onOpen={(entry) => {
              goTo([...path, entry]);
            }}
            onChoose={(entry) => void choose(entry)}
            isChoosing={updateState.isLoading}
          />
        ))}
      </Stack>
      {parent !== undefined && parent.kind !== 'site' && (
        <Flex
          align="center"
          justify="space-between"
          gap={3}
          wrap="wrap"
          px={3}
          py={2.5}
          borderTopWidth="1px"
          borderColor="border.subtle"
          bg="bg.sidebar"
        >
          <Text fontSize="sm" color="fg.muted">
            {t('sources.folderHint')}
          </Text>
          <Button
            size="sm"
            variant="primary"
            isLoading={updateState.isLoading}
            onClick={() => void choose(parent)}
          >
            {t('sources.syncFolder', { name: parent.name })}
          </Button>
        </Flex>
      )}
    </Box>
  );
}

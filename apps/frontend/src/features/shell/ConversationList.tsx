import {
  AlertDialog,
  AlertDialogBody,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogOverlay,
  Box,
  Button,
  Flex,
  IconButton,
  Input,
  Link,
  Menu,
  MenuButton,
  MenuItem,
  MenuList,
  Spinner,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router';

import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { MoreIcon } from '../../shared/components/icons';
import {
  useDeleteConversationMutation,
  useListConversationsQuery,
  useRenameConversationMutation,
  type Conversation,
} from '../chat/chatApi';
import { groupConversations } from './conversationGroups';
import { useI18n } from '../../i18n/context';

/** How often the list is read again while an answer is being written in one of the chats. */
const GENERATING_POLL_MS = 3000;

/** The backend limit for a title (API_CONTRACTS.md §2.13). */
const TITLE_MAX = 200;

function RenameInput({ conversation, onDone }: { conversation: Conversation; onDone: () => void }) {
  const { t } = useI18n();
  const [rename, renaming] = useRenameConversationMutation();
  const [title, setTitle] = useState(conversation.title);
  const done = useRef(false);

  const save = () => {
    if (done.current) return;
    done.current = true;
    const trimmed = title.trim();
    if (trimmed === '' || trimmed === conversation.title || trimmed.length > TITLE_MAX) {
      onDone();
      return;
    }
    void rename({ id: conversation.id, title: trimmed })
      .unwrap()
      .catch(() => undefined)
      .finally(onDone);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      save();
    } else if (event.key === 'Escape') {
      // Esc cancels the renaming only, not the source panel beside the chat too.
      event.preventDefault();
      done.current = true;
      onDone();
    }
  };
  return (
    <Input
      size="sm"
      autoFocus
      aria-label={t('chats.titleInput')}
      value={title}
      maxLength={TITLE_MAX}
      isDisabled={renaming.isLoading}
      onChange={(event) => {
        setTitle(event.target.value);
      }}
      onKeyDown={onKeyDown}
      onBlur={save}
      borderRadius="lg"
      bg="bg.surface"
    />
  );
}

function ConversationRow({
  conversation,
  active,
  onNavigate,
  onRename,
  onDelete,
}: {
  conversation: Conversation;
  active: boolean;
  onNavigate: () => void;
  onRename: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  return (
    <Flex
      role="group"
      align="center"
      borderRadius="lg"
      {...(active && { bg: 'bg.active' })}
      _hover={{ bg: active ? 'bg.active' : 'bg.hover' }}
    >
      <Link
        as={RouterLink}
        to={`/chat/${conversation.id}`}
        onClick={onNavigate}
        flex="1"
        minW={0}
        px={3}
        py={2}
        fontSize="sm"
        fontWeight={active ? 700 : 400}
        color="fg.default"
        display="block"
        whiteSpace="nowrap"
        overflow="hidden"
        textOverflow="ellipsis"
        _hover={{ textDecoration: 'none' }}
        aria-current={active ? 'page' : undefined}
        data-testid="conversation-link"
      >
        {conversation.title}
      </Link>
      {conversation.generating && (
        <Spinner
          size="xs"
          speed="0.8s"
          color="fg.subtle"
          flexShrink={0}
          mx={1}
          label={t('chats.generating')}
          data-testid="conversation-generating"
        />
      )}
      <Menu placement="bottom-end" isLazy>
        <MenuButton
          as={IconButton}
          icon={<MoreIcon />}
          aria-label={t('chats.options', { title: conversation.title })}
          size="xs"
          variant="ghost"
          me={1}
          opacity={{ base: 1, md: active ? 1 : 0 }}
          _groupHover={{ opacity: 1 }}
          _focusVisible={{ opacity: 1 }}
          _expanded={{ opacity: 1 }}
        />
        <MenuList minW="160px">
          <MenuItem onClick={onRename}>{t('common.rename')}</MenuItem>
          <MenuItem onClick={onDelete} color="status.danger">
            {t('common.delete')}
          </MenuItem>
        </MenuList>
      </Menu>
    </Flex>
  );
}

function DeleteDialog({
  conversation,
  onClose,
  onDeleted,
}: {
  conversation: Conversation | null;
  onClose: () => void;
  onDeleted: (id: string) => void;
}) {
  const { t } = useI18n();
  const cancel = useRef<HTMLButtonElement>(null);
  const [remove, removal] = useDeleteConversationMutation();
  const close = () => {
    removal.reset();
    onClose();
  };
  return (
    <AlertDialog isOpen={conversation !== null} leastDestructiveRef={cancel} onClose={close} isCentered>
      <AlertDialogOverlay>
        <AlertDialogContent>
          <AlertDialogHeader fontSize="lg">{t('chats.deleteTitle')}</AlertDialogHeader>
          <AlertDialogBody>
            <Stack spacing={3}>
              <Text>{t('chats.deleteText', { title: conversation?.title ?? '' })}</Text>
              {removal.isError && (
                <ApiErrorAlert error={toApiError(removal.error)} title={t('chats.deleteFailed')} />
              )}
            </Stack>
          </AlertDialogBody>
          <AlertDialogFooter gap={3}>
            <Button ref={cancel} variant="ghost" onClick={close}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="dangerSolid"
              isLoading={removal.isLoading}
              onClick={() => {
                if (conversation === null) return;
                void remove(conversation.id)
                  .unwrap()
                  .then(() => {
                    removal.reset();
                    onDeleted(conversation.id);
                  })
                  .catch(() => undefined);
              }}
            >
              {t('common.delete')}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialogOverlay>
    </AlertDialog>
  );
}

/**
 * The user's own chats (`GET /conversations`; the backend returns only the owner's). Grouped by the last
 * message, with rename and delete in a small menu on each row.
 */
export function ConversationList({
  activeId,
  onNavigate,
}: {
  activeId: string | undefined;
  onNavigate: () => void;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();
  // While an answer is being written somewhere (ADR-039), the list is read again: its indicator goes away
  // when the answer is done, also when the user is elsewhere.
  const [polling, setPolling] = useState(false);
  const list = useListConversationsQuery({}, { pollingInterval: polling ? GENERATING_POLL_MS : 0 });
  const generating = list.data?.items.some((conversation) => conversation.generating) ?? false;
  if (generating !== polling) setPolling(generating);
  const [editing, setEditing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const groups = useMemo(() => groupConversations(list.data?.items ?? []), [list.data]);

  if (list.isLoading) {
    return (
      <Flex justify="center" py={4}>
        <Spinner size="sm" color="fg.subtle" />
      </Flex>
    );
  }
  if (list.isError) {
    return <ApiErrorAlert error={toApiError(list.error)} title={t('chats.loadFailed')} />;
  }
  if (groups.length === 0) {
    return (
      <Text fontSize="sm" color="fg.subtle" px={3} py={2}>
        {t('chats.empty')}
      </Text>
    );
  }
  return (
    <Box as="nav" aria-label={t('chats.nav')}>
      <Stack spacing={4}>
        {groups.map((group) => (
          <Stack key={group.label} spacing={0.5}>
            <Text fontSize="xs" fontWeight={700} color="fg.subtle" px={3} pb={1}>
              {t(group.label)}
            </Text>
            {group.items.map((conversation) =>
              editing === conversation.id ? (
                <RenameInput
                  key={conversation.id}
                  conversation={conversation}
                  onDone={() => {
                    setEditing(null);
                  }}
                />
              ) : (
                <ConversationRow
                  key={conversation.id}
                  conversation={conversation}
                  active={conversation.id === activeId}
                  onNavigate={onNavigate}
                  onRename={() => {
                    setEditing(conversation.id);
                  }}
                  onDelete={() => {
                    setDeleting(conversation);
                  }}
                />
              ),
            )}
          </Stack>
        ))}
      </Stack>
      <DeleteDialog
        conversation={deleting}
        onClose={() => {
          setDeleting(null);
        }}
        onDeleted={(id) => {
          setDeleting(null);
          if (id === activeId) void navigate('/chat', { replace: true });
        }}
      />
    </Box>
  );
}

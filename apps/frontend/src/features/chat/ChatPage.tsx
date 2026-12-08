import {
  Alert,
  AlertDescription,
  AlertIcon,
  Badge,
  Box,
  Button,
  Code,
  Flex,
  Heading,
  HStack,
  IconButton,
  Link,
  Spinner,
  Stack,
  Text,
  Textarea,
  useToast,
} from '@chakra-ui/react';
import { keyframes } from '@emotion/react';
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { Link as RouterLink, useLocation, useNavigate, useParams, useSearchParams } from 'react-router';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n, type Lookup } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { config } from '../../shared/config/env';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { AuthorLink } from '../../shared/components/Attribution';
import {
  ArrowUpIcon,
  ChatBubbleIcon,
  CloseIcon,
  CopyIcon,
  RefreshIcon,
  SparkleIcon,
  StopIcon,
} from '../../shared/components/icons';
import { Select } from '../../shared/components/Select';
import { useGetAssistantQuery, useListAssistantsQuery, type Assistant } from '../assistants/assistantsApi';
import { SetupHints } from '../assistants/SetupHints';
import { useSetupStatus } from '../assistants/setupStatus';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { SOURCE_PANEL_TRANSITION_MS, SourceSplit } from '../viewer/SourcePanel';
import { SourcePanelContext } from '../viewer/sourcePanelContext';
import { AnswerMarkdown } from './AnswerMarkdown';
import { ChatModelBar } from './ChatModelBar';
import {
  useGetConversationQuery,
  useListMessagesQuery,
  type ChatMessage,
  type Citation,
  type SourceAddress,
} from './chatApi';
import { CitationCards } from './CitationCards';
import { splitQuote, withQuote } from './quote';
import { COPIED_TOAST_ID, QUOTABLE_ATTRIBUTE, SelectionToolbar } from './SelectionToolbar';
import { useChatTurn, type Turn } from './useChatTurn';
import { useScrollAnchor } from './useScrollAnchor';

/** The backend limit for a message (API_CONTRACTS.md §3.1). */
const MAX_LENGTH = 8000;
/** The reading column of the chat. */
const COLUMN = '760px';
const MARKER = /\s?\[c\d{1,4}\]/g;
/** The message box grows with the text up to this height, then scrolls. */
const COMPOSER_MAX_HEIGHT = 220;

/** Fits the message box to its text (with the placeholder when empty) at its current width. */
function fitComposerHeight(element: HTMLTextAreaElement): void {
  element.style.height = 'auto';
  element.style.height = `${Math.min(element.scrollHeight, COMPOSER_MAX_HEIGHT)}px`;
}

interface Note {
  label: MessageKey;
  color: string;
}

const STATUS_NOTES: Partial<Record<ChatMessage['status'], Note>> = {
  stopped: { label: 'chat.status.stopped', color: 'yellow' },
  failed: { label: 'chat.status.failed', color: 'red' },
  streaming: { label: 'chat.status.streaming', color: 'blue' },
};
/** A complete answer cut at the assistant's answer token limit. */
const TRUNCATED_NOTE: Note = { label: 'chat.status.truncated', color: 'orange' };

/** The model spent the whole answer limit (on reasoning) and wrote nothing: the limit has to be raised. */
const OUTPUT_LIMIT_REACHED = 'output_limit_reached';

function noteOf(message: ChatMessage): Note | undefined {
  return message.status === 'completed' && message.finish_reason === 'length'
    ? TRUNCATED_NOTE
    : STATUS_NOTES[message.status];
}

/** What went wrong with a saved answer, in words; `undefined` when the code has no text of its own. */
function failureText(message: ChatMessage, lookup: Lookup): string | undefined {
  return message.status === 'failed' && message.error_code !== null
    ? lookup(`chat.stream.${message.error_code}`)
    : undefined;
}

/**
 * Where to raise the answer token limit: a link to the assistant's settings for those who manage assistants,
 * otherwise who to ask. A convenience only: the settings page checks the permission again.
 */
function OutputLimitHelp({ assistantId }: { assistantId: string | null }) {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.assistantsManage);
  return canManage && assistantId !== null ? (
    <Link
      as={RouterLink}
      to={`/admin/assistants/${assistantId}`}
      color="fg.accent"
      fontWeight="medium"
      data-testid="output-limit-settings"
    >
      {t('chat.outputLimit.openSettings')}
    </Link>
  ) : (
    <Text fontSize="sm">{t('chat.outputLimit.askAdmin')}</Text>
  );
}

const blink = keyframes`
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
`;

function Disclaimer() {
  const { t } = useI18n();
  return (
    <Text fontSize="xs" color="fg.subtle" textAlign="center" mt={2}>
      {t('chat.disclaimer')}
      {config.showAuthorLink && (
        <>
          {' · '}
          <AuthorLink />
        </>
      )}
    </Text>
  );
}

/** A quote above a question: in the composer and, once sent, in the question's bubble. */
function QuoteBlock({ text, onRemove }: { text: string; onRemove?: () => void }) {
  const { t } = useI18n();
  return (
    <Flex
      align="flex-start"
      gap={2}
      borderStartWidth="3px"
      borderColor="border.strong"
      ps={3}
      color="fg.muted"
      fontSize="sm"
      role="group"
      aria-label={t('chat.quote.label')}
      data-testid="quote"
    >
      <Text
        flex="1"
        minW={0}
        whiteSpace="pre-wrap"
        wordBreak="break-word"
        {...(onRemove !== undefined && { noOfLines: 3 })}
      >
        {text}
      </Text>
      {onRemove !== undefined && (
        <IconButton
          aria-label={t('chat.quote.remove')}
          icon={<CloseIcon boxSize={3.5} />}
          size="xs"
          variant="ghost"
          borderRadius="full"
          onClick={onRemove}
        />
      )}
    </Flex>
  );
}

function UserBubble({ text }: { text: string }) {
  // A quote sent with the question is shown apart from it (quote.ts).
  const { quote, text: question } = splitQuote(text);
  return (
    <Stack alignSelf="flex-end" maxW="85%" spacing={1.5} align="flex-end" {...{ [QUOTABLE_ATTRIBUTE]: '' }}>
      {quote !== null && <QuoteBlock text={quote} />}
      <Box
        bg="bg.userBubble"
        px={4}
        py={2.5}
        borderRadius="2xl"
        borderTopRightRadius="md"
        data-testid="question"
      >
        <Text whiteSpace="pre-wrap" wordBreak="break-word" lineHeight="tall">
          {question}
        </Text>
      </Box>
    </Stack>
  );
}

function CopyButton({ text }: { text: string }) {
  const { t } = useI18n();
  const toast = useToast();
  // The clipboard API exists only on secure origins (HTTPS or localhost).
  const clipboard = (navigator as Partial<Navigator>).clipboard;
  if (clipboard === undefined) return null;
  const copy = () => {
    clipboard
      .writeText(text.replace(MARKER, ''))
      .then(() => {
        // One toast however often the button is pressed.
        if (!toast.isActive(COPIED_TOAST_ID)) {
          toast({ id: COPIED_TOAST_ID, title: t('chat.copied'), status: 'success', duration: 1500 });
        }
      })
      .catch(() => toast({ title: t('chat.copyFailed'), status: 'error', duration: 3000 }));
  };
  return (
    <Button size="xs" variant="ghost" color="fg.subtle" leftIcon={<CopyIcon boxSize={3.5} />} onClick={copy}>
      {t('chat.copy')}
    </Button>
  );
}

function AnswerBlock({
  text,
  citations,
  note,
  streaming = false,
  done = true,
  children,
}: {
  text: string;
  citations: Citation[];
  note?: Note | undefined;
  streaming?: boolean;
  done?: boolean;
  children?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <Box
      alignSelf="stretch"
      data-testid="assistant-message"
      {...{ [QUOTABLE_ATTRIBUTE]: '' }}
      sx={
        streaming
          ? {
              '.answer-markdown > :last-child::after': {
                content: '"▍"',
                marginInlineStart: '1px',
                color: 'fg.accent',
                animation: `${blink} 1s step-end infinite`,
              },
            }
          : {}
      }
    >
      {text !== '' && <AnswerMarkdown text={text} citations={citations} />}
      {note !== undefined && (
        <Badge colorScheme={note.color} mt={1} borderRadius="full" px={2}>
          {t(note.label)}
        </Badge>
      )}
      {children}
      <CitationCards citations={citations} />
      {done && text !== '' && (
        <HStack mt={2} spacing={1}>
          <CopyButton text={text} />
        </HStack>
      )}
    </Box>
  );
}

function PendingTurn({
  turn,
  assistantId,
  onRetry,
}: {
  turn: Turn;
  assistantId: string | null;
  onRetry: () => void;
}) {
  const { t } = useI18n();
  const running = turn.status === 'sending' || turn.status === 'streaming';
  const note =
    turn.status === 'stopped'
      ? STATUS_NOTES.stopped
      : turn.status === 'completed' && turn.finishReason === 'length'
        ? TRUNCATED_NOTE
        : running && turn.answer === ''
          ? ({ label: 'chat.status.searching', color: 'purple' } as const)
          : undefined;
  return (
    <>
      <UserBubble text={turn.question} />
      <AnswerBlock
        text={turn.answer}
        citations={turn.citations}
        note={note}
        streaming={turn.status === 'streaming' && turn.answer !== ''}
        done={!running}
      >
        {turn.error !== null && (
          <Alert status="error" borderRadius="xl" mt={2} alignItems="flex-start" data-testid="turn-error">
            <AlertIcon />
            <Stack spacing={2} flex="1">
              <AlertDescription>
                <Text>{turn.error.message}</Text>
                {turn.error.code === OUTPUT_LIMIT_REACHED && <OutputLimitHelp assistantId={assistantId} />}
                {turn.error.correlationId !== undefined && (
                  <Text fontSize="sm">
                    {t('common.requestId')} <Code>{turn.error.correlationId}</Code>
                  </Text>
                )}
              </AlertDescription>
              <Box>
                <Button size="sm" variant="outline" leftIcon={<RefreshIcon boxSize={4} />} onClick={onRetry}>
                  {t('chat.retry')}
                </Button>
              </Box>
            </Stack>
          </Alert>
        )}
      </AnswerBlock>
    </>
  );
}

function History({
  conversationId,
  assistantId,
  turn,
}: {
  conversationId: string;
  assistantId: string | null;
  turn: Turn | null;
}) {
  const { t, lookup } = useI18n();
  const messages = useListMessagesQuery(conversationId);
  if (messages.isLoading) {
    return (
      <Flex justify="center" py={8}>
        <Spinner color="fg.subtle" />
      </Flex>
    );
  }
  if (messages.isError || messages.data === undefined) {
    return <ApiErrorAlert error={toApiError(messages.error)} title={t('chat.messagesFailed')} />;
  }
  // The page holds the newest messages first; the turn being answered is shown by the caller.
  const hidden = new Set(
    turn?.start !== null && turn?.start !== undefined
      ? [turn.start.user_message_id, turn.start.assistant_message_id]
      : [],
  );
  const ordered = [...messages.data.items].reverse().filter((message) => !hidden.has(message.id));
  return (
    <>
      {messages.data.next_cursor !== null && (
        <Text fontSize="sm" color="fg.subtle" textAlign="center">
          {t('chat.onlyLatest')}
        </Text>
      )}
      {ordered.map((message) =>
        message.role === 'user' ? (
          <UserBubble key={message.id} text={message.content} />
        ) : (
          <AnswerBlock
            key={message.id}
            text={message.content}
            citations={message.citations}
            note={noteOf(message)}
            done={message.status !== 'streaming'}
          >
            {failureText(message, lookup) !== undefined && (
              <Alert
                status="error"
                borderRadius="xl"
                mt={2}
                alignItems="flex-start"
                data-testid="message-error"
              >
                <AlertIcon />
                <AlertDescription>
                  <Stack spacing={1}>
                    <Text>{failureText(message, lookup)}</Text>
                    {message.error_code === OUTPUT_LIMIT_REACHED && (
                      <OutputLimitHelp assistantId={assistantId} />
                    )}
                  </Stack>
                </AlertDescription>
              </Alert>
            )}
          </AnswerBlock>
        ),
      )}
    </>
  );
}

function Composer({
  disabled,
  busy,
  canStop,
  stopping,
  onSend,
  onStop,
  quote = null,
  onRemoveQuote,
  autoFocus = false,
}: {
  disabled: boolean;
  busy: boolean;
  canStop: boolean;
  stopping: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  /** Text quoted from the chat, sent above the question (quote.ts). */
  quote?: string | null;
  onRemoveQuote?: () => void;
  autoFocus?: boolean;
}) {
  const { t } = useI18n();
  const [text, setText] = useState('');
  const box = useRef<HTMLTextAreaElement>(null);
  const trimmed = text.trim();
  const length = withQuote(quote, trimmed).length;
  const tooLong = length > MAX_LENGTH;
  const canSend = !disabled && !busy && trimmed !== '' && !tooLong;

  // Grows with the text up to a limit, then scrolls.
  useEffect(() => {
    const element = box.current;
    if (element !== null) fitComposerHeight(element);
  }, [text]);

  // The height depends on the width too: the text and the placeholder wrap differently when the box gets wider
  // or narrower (the page settling into the phone layout, a turned phone, a resized window).
  useEffect(() => {
    const element = box.current;
    if (element === null || typeof ResizeObserver === 'undefined') return;
    let width = element.clientWidth;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      // A new height alone is the box's own fitting: measuring again would loop.
      if (element.clientWidth === width) return;
      width = element.clientWidth;
      // In the next frame: a size changed inside the observer's callback is reported as a resize loop error.
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        fitComposerHeight(element);
      });
    });
    observer.observe(element);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, []);

  // A new quote: the question about it is typed next.
  useEffect(() => {
    if (quote !== null) box.current?.focus();
  }, [quote]);

  const submit = () => {
    if (!canSend) return;
    onSend(withQuote(quote, trimmed));
    setText('');
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends, Shift+Enter starts a new line; Enter while composing (IME) does neither.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };
  return (
    <Box>
      <Box
        borderWidth="1px"
        borderColor="border.strong"
        borderRadius="3xl"
        bg="bg.surface"
        ps={5}
        pe={2}
        py={2}
        boxShadow="sm"
        transition="border-color 120ms ease-out"
        _focusWithin={{ borderColor: 'brand.400' }}
        opacity={disabled ? 0.6 : 1}
      >
        {quote !== null && (
          <Box pt={2} pe={2} pb={1}>
            <QuoteBlock text={quote} {...(onRemoveQuote !== undefined && { onRemove: onRemoveQuote })} />
          </Box>
        )}
        <Flex align="flex-end" gap={2}>
          <Textarea
            ref={box}
            aria-label={t('chat.message')}
            placeholder={t('chat.placeholder')}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
            }}
            onKeyDown={onKeyDown}
            isDisabled={disabled}
            autoFocus={autoFocus}
            rows={1}
            resize="none"
            variant="unstyled"
            fontSize="md"
            py={2}
            minH="40px"
            lineHeight="tall"
          />
          {busy ? (
            <IconButton
              aria-label={t('chat.stop')}
              icon={<StopIcon boxSize={5} />}
              borderRadius="full"
              variant="primary"
              onClick={onStop}
              isDisabled={!canStop || stopping}
              isLoading={stopping}
            />
          ) : (
            <IconButton
              aria-label={t('chat.send')}
              icon={<ArrowUpIcon boxSize={5} />}
              borderRadius="full"
              variant="primary"
              onClick={submit}
              isDisabled={!canSend}
            />
          )}
        </Flex>
      </Box>
      {tooLong && (
        <Text fontSize="xs" color="status.danger" mt={1} px={4}>
          {t('chat.tooLong', { length, max: MAX_LENGTH })}
        </Text>
      )}
    </Box>
  );
}

function AssistantPicker({
  assistants,
  value,
  onChange,
}: {
  assistants: Assistant[];
  value: string;
  onChange: (id: string) => void;
}) {
  const { t } = useI18n();
  return (
    <Select
      aria-label={t('chat.assistant')}
      variant="chip"
      maxW="full"
      leftIcon={<SparkleIcon boxSize={4} />}
      value={value}
      onChange={onChange}
      options={assistants.map((assistant) => ({ value: assistant.id, label: assistant.name }))}
    />
  );
}

function NoAssistants() {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.assistantsManage);
  const canReadProviders = useHasPermission(PERMISSIONS.providersRead);
  const status = useSetupStatus({ skip: !(canManage && canReadProviders) });
  return (
    <Flex flex="1" align="center" justify="center" px={4}>
      <Stack spacing={3} align="center" textAlign="center" maxW="md" w="full" data-testid="no-assistants">
        <Flex
          boxSize={14}
          borderRadius="full"
          bg="bg.active"
          color="fg.accent"
          align="center"
          justify="center"
        >
          <ChatBubbleIcon boxSize={6} />
        </Flex>
        {canManage ? (
          <>
            <Heading size="md">{t('chat.setUpTitle')}</Heading>
            <Text color="fg.muted">{t('chat.setUpLead')}</Text>
            {status.isLoading && canReadProviders ? (
              <Spinner />
            ) : (
              <SetupHints
                status={
                  canReadProviders && !status.isError
                    ? status
                    : { ...status, missingChat: false, missingSearch: false }
                }
                withAssistant
              />
            )}
          </>
        ) : (
          <>
            <Heading size="md">{t('chat.noAssistants')}</Heading>
            <Text color="fg.muted">{t('chat.contactAdmin')}</Text>
          </>
        )}
      </Stack>
    </Flex>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <Flex flex="1" align="center" justify="center" px={4}>
      <Box w="full" maxW={COLUMN}>
        {children}
      </Box>
    </Flex>
  );
}

/**
 * The chat (API_CONTRACTS.md §3), the main window of the app. Every message is authorized by the backend
 * again (ADR-005); the page only hides what cannot work. The answer streams over `fetch`; leaving the page or
 * the conversation aborts it.
 */
export function ChatPage() {
  const { t } = useI18n();
  const { conversationId } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { turn, send, resume, stop, clear, busy } = useChatTurn();
  const history = useListMessagesQuery(conversationId ?? '', { skip: conversationId === undefined });
  // Answers already followed again here: one that cannot be followed is not tried in a loop.
  const followed = useRef(new Set<string>());
  const assistants = useListAssistantsQuery({}, { skip: conversationId !== undefined });
  const conversation = useGetConversationQuery(conversationId ?? '', { skip: conversationId === undefined });
  const [chosen, setChosen] = useState<string | null>(searchParams.get('assistant'));
  const [source, setSource] = useState<SourceAddress | null>(null);
  // The open source belongs to its conversation: another one starts without it. A new chat that just got its
  // address (while the answer streams) is the same conversation.
  const [sourceFor, setSourceFor] = useState(conversationId);
  if (sourceFor !== conversationId) {
    setSourceFor(conversationId);
    if (!(sourceFor === undefined && turn?.start?.conversation_id === conversationId)) setSource(null);
  }
  // A quote waiting in the composer. «Start a new chat» from a selection brings one along in the history state;
  // any other navigation starts without it.
  const incoming = (location.state as { quote?: unknown } | null)?.quote;
  const [quote, setQuote] = useState<string | null>(typeof incoming === 'string' ? incoming : null);
  const [quoteFor, setQuoteFor] = useState(location.key);
  if (quoteFor !== location.key) {
    setQuoteFor(location.key);
    setQuote(typeof incoming === 'string' ? incoming : null);
    if (typeof incoming === 'string') setChosen(searchParams.get('assistant'));
  }
  const bottom = useRef<HTMLDivElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  // The chat column narrows and widens with the source panel: the place being read stays where it is.
  const { hold, release } = useScrollAnchor(scroller);
  const opener = useRef<HTMLElement | null>(null);
  const openSource = useCallback(
    (address: SourceAddress, from: HTMLElement) => {
      hold(from, SOURCE_PANEL_TRANSITION_MS + 100);
      opener.current = from;
      setSource(address);
    },
    [hold],
  );
  const closeSource = useCallback(() => {
    hold(opener.current, SOURCE_PANEL_TRANSITION_MS + 100);
    setSource(null);
  }, [hold]);
  const holdPlace = useCallback(() => {
    hold();
  }, [hold]);

  // A new chat defaults to the requested or the first available assistant.
  const available = assistants.data?.items.filter((assistant) => assistant.availability.available) ?? [];
  const selected = available.find((assistant) => assistant.id === chosen) ?? available[0];
  const assistantId = selected?.id ?? null;
  // The assistant that answers here: of the open conversation, or the one chosen for a new chat.
  const answerAssistantId = conversation.data?.assistant.id ?? assistantId;
  // Its models (ADR-038): a new chat has them in the list; an open conversation reads its assistant.
  const conversationAssistant = useGetAssistantQuery(conversation.data?.assistant.id ?? '', {
    skip: conversation.data?.assistant.available !== true,
  });
  const models = (conversationId === undefined ? selected : conversationAssistant.data)?.models ?? [];
  // A model picked under the message box belongs to this conversation (or to this new chat's assistant).
  const modelScope = conversationId ?? `new:${assistantId ?? ''}`;
  const [picked, setPicked] = useState<{ scope: string; id: string } | null>(null);
  const pickedId = picked !== null && picked.scope === modelScope ? picked.id : undefined;
  const allowed = (id: string | null | undefined) =>
    id !== null && id !== undefined && models.some((model) => model.id === id) ? id : undefined;
  const modelId =
    allowed(pickedId) ??
    allowed(conversation.data?.model_config_id) ??
    models.find((model) => model.default)?.id;
  const pickModel = (id: string) => {
    setPicked({ scope: modelScope, id });
  };

  // Another conversation (or a new chat) was opened: the turn of the previous one is no longer shown.
  const turnConversation = turn === null ? undefined : (turn.start?.conversation_id ?? null);
  useEffect(() => {
    if (turnConversation === undefined) return;
    if (turnConversation === null ? conversationId !== undefined : turnConversation !== conversationId) {
      clear();
    }
    // Only a change of the route matters here, not the turn starting.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId]);

  // Coming back to an answer still being written (ADR-039): follow it, with the text written so far.
  useEffect(() => {
    if (conversationId === undefined || turn !== null || history.data === undefined) return;
    const [last, before] = history.data.items; // newest first
    const runId = last?.generation_run_id;
    if (last?.role !== 'assistant' || last.status !== 'streaming' || runId === undefined || runId === null) {
      return;
    }
    if (followed.current.has(runId)) return;
    followed.current.add(runId);
    const question = before?.role === 'user' ? before : undefined;
    void resume({
      question: question?.content ?? '',
      start: {
        conversation_id: conversationId,
        user_message_id: question?.id ?? '',
        assistant_message_id: last.id,
        generation_run_id: runId,
        created_at: last.created_at,
      },
    });
  }, [conversationId, turn, history.data, resume]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' });
  }, [turn?.answer, turn?.status, conversationId]);

  const onSend = (question: string) => {
    setQuote(null);
    const chosenModel = allowed(pickedId);
    void send({
      conversationId: conversationId ?? null,
      assistantId,
      question,
      ...(chosenModel !== undefined && { modelConfigId: chosenModel }),
      onStarted: (start) => {
        if (conversationId === undefined) {
          // The conversation keeps the model: the choice moves with it to its address.
          if (chosenModel !== undefined) setPicked({ scope: start.conversation_id, id: chosenModel });
          void navigate(`/chat/${start.conversation_id}`, { replace: true });
        }
      },
    });
  };

  // «Start a new chat» from a selection: the same assistant, when it can still be used.
  const newChatAssistant =
    conversationId === undefined
      ? assistantId
      : conversation.data?.assistant.available === true
        ? conversation.data.assistant.id
        : null;
  const quoteProps = {
    quote,
    onRemoveQuote: () => {
      setQuote(null);
    },
  };

  const showTurn =
    turn !== null &&
    (conversationId === undefined || turn.start === null || turn.start.conversation_id === conversationId);

  let content: ReactNode;
  if (conversationId === undefined && !showTurn) {
    // A new chat: greeting, assistant and the message box in the middle of the screen.
    if (assistants.isLoading) {
      content = (
        <Flex flex="1" align="center" justify="center">
          <Spinner color="fg.subtle" />
        </Flex>
      );
    } else if (assistants.isError || assistants.data === undefined) {
      content = (
        <Centered>
          <ApiErrorAlert error={toApiError(assistants.error)} title={t('chat.assistantsFailed')} />
        </Centered>
      );
    } else if (selected === undefined) {
      content = <NoAssistants />;
    } else {
      content = (
        <Flex flex="1" overflowY="auto" direction="column" px={4}>
          <Stack spacing={6} w="full" maxW={COLUMN} mx="auto" my="auto" py={8} align="center">
            <Heading
              as="h1"
              textAlign="center"
              fontSize={{ base: '28px', md: '36px' }}
              lineHeight={{ base: '36px', md: '44px' }}
            >
              {t('chat.greeting')}
            </Heading>
            <Stack spacing={2} align="center" maxW="full">
              <AssistantPicker
                assistants={available}
                value={selected.id}
                onChange={(id) => {
                  setChosen(id);
                }}
              />
              {selected.description !== null && selected.description !== '' && (
                <Text fontSize="sm" color="fg.muted" textAlign="center" data-testid="assistant-description">
                  {selected.description}
                </Text>
              )}
            </Stack>
            <Box w="full">
              <Composer
                disabled={false}
                busy={busy}
                canStop={false}
                stopping={false}
                onSend={onSend}
                onStop={() => undefined}
                {...quoteProps}
                autoFocus
              />
              <ChatModelBar
                assistantId={assistantId}
                models={models}
                value={modelId}
                onChange={pickModel}
                disabled={busy}
              />
              <Disclaimer />
            </Box>
          </Stack>
        </Flex>
      );
    }
  } else if (conversation.isError) {
    content = (
      <Centered>
        <ApiErrorAlert error={toApiError(conversation.error)} title={t('chat.openFailed')} />
      </Centered>
    );
  } else {
    const unavailable = conversationId !== undefined && conversation.data?.assistant.available === false;
    const blocked = conversationId === undefined ? assistantId === null : conversation.data === undefined;
    content = (
      <>
        {conversation.data !== undefined && (
          <Flex
            px={{ base: 4, md: 6 }}
            py={3}
            borderBottomWidth="1px"
            borderColor="border.subtle"
            align="baseline"
            gap={2}
            minW={0}
            flexShrink={0}
          >
            <Heading as="h1" size="sm" noOfLines={1} wordBreak="break-word">
              {conversation.data.title}
            </Heading>
            <Text fontSize="sm" color="fg.subtle" noOfLines={1} flexShrink={0}>
              · {conversation.data.assistant.name ?? t('chat.deletedAssistant')}
            </Text>
          </Flex>
        )}
        <Box ref={scroller} flex="1" overflowY="auto" minH={0}>
          <Stack ref={transcript} spacing={6} maxW={COLUMN} mx="auto" px={4} py={6} data-testid="transcript">
            {conversationId !== undefined && (
              <History
                conversationId={conversationId}
                assistantId={answerAssistantId}
                turn={showTurn ? turn : null}
              />
            )}
            {showTurn && (
              <PendingTurn
                turn={turn}
                assistantId={answerAssistantId}
                onRetry={() => {
                  onSend(turn.question);
                }}
              />
            )}
            <div ref={bottom} />
          </Stack>
          <SelectionToolbar
            container={transcript}
            onQuote={setQuote}
            onNewChat={
              newChatAssistant === null
                ? undefined
                : (text) => {
                    void navigate(`/chat?assistant=${encodeURIComponent(newChatAssistant)}`, {
                      state: { quote: text },
                    });
                  }
            }
          />
        </Box>
        <Box px={4} pb={3} pt={2} flexShrink={0}>
          <Box maxW={COLUMN} mx="auto">
            {unavailable && (
              <Alert
                status="warning"
                variant="subtle"
                borderRadius="xl"
                mb={3}
                bg="bg.highlight"
                data-testid="assistant-unavailable"
              >
                <AlertIcon />
                <AlertDescription fontSize="sm">{t('chat.assistantGone')}</AlertDescription>
              </Alert>
            )}
            <Composer
              disabled={unavailable || blocked}
              busy={busy}
              canStop={turn?.start !== null && turn?.start !== undefined}
              stopping={turn?.stopping ?? false}
              onSend={onSend}
              onStop={() => {
                void stop();
              }}
              {...quoteProps}
            />
            {!unavailable && (
              <ChatModelBar
                assistantId={answerAssistantId}
                models={models}
                value={modelId}
                onChange={pickModel}
                disabled={busy}
              />
            )}
            <Disclaimer />
          </Box>
        </Box>
      </>
    );
  }

  return (
    <SourcePanelContext.Provider value={openSource}>
      <SourceSplit
        address={source}
        onClose={closeSource}
        opener={opener}
        onResizeStart={holdPlace}
        onResizeEnd={release}
      >
        {content}
      </SourceSplit>
    </SourcePanelContext.Provider>
  );
}

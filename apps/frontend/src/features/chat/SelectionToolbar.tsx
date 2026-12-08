import { Box, Button, HStack, Portal, useToast } from '@chakra-ui/react';
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react';

import { useI18n } from '../../i18n/context';
import { ChatBubbleIcon, CopyIcon, QuoteIcon } from '../../shared/components/icons';
import { textOfRange } from './quote';

/** Marks one message whose text can be quoted; a selection must stay inside one such element. */
export const QUOTABLE_ATTRIBUTE = 'data-quotable';

/** The toast of a copy: one at a time, however often the button is pressed. */
export const COPIED_TOAST_ID = 'chat-copied';

const GAP = 8;
const MARGIN = 8;
const TOOLBAR_HEIGHT = 40;

interface Selected {
  text: string;
  /** Where the toolbar stands, in viewport pixels: the middle of the selection and its top or bottom edge. */
  x: number;
  y: number;
  below: boolean;
}

function messageOf(node: Node | null, container: HTMLElement): Element | null {
  const element = node instanceof Element ? node : (node?.parentElement ?? null);
  const message = element?.closest(`[${QUOTABLE_ATTRIBUTE}]`) ?? null;
  return message !== null && container.contains(message) ? message : null;
}

/** The current selection when it lies inside one message of the transcript, otherwise null. */
function readSelection(container: HTMLElement | null): Selected | null {
  const selection = document.getSelection();
  if (container === null || selection === null || selection.isCollapsed || selection.rangeCount === 0) {
    return null;
  }
  const message = messageOf(selection.anchorNode, container);
  if (message === null || message !== messageOf(selection.focusNode, container)) return null;
  const range = selection.getRangeAt(0);
  const text = textOfRange(range);
  if (text === '') return null;
  // jsdom has no layout: fall back to the message itself.
  const rect =
    typeof range.getBoundingClientRect === 'function'
      ? range.getBoundingClientRect()
      : message.getBoundingClientRect();
  const below = rect.top - GAP - TOOLBAR_HEIGHT < MARGIN;
  return { text, x: rect.left + rect.width / 2, y: below ? rect.bottom + GAP : rect.top - GAP, below };
}

/**
 * The small toolbar by a selection inside one message of the chat (as in Claude.ai and ChatGPT): start a new
 * chat with the quote, quote it here, or copy it. It shows once the mouse or the keyboard has finished selecting
 * and goes away when the selection does, on a click elsewhere, on Esc and on scrolling. While it shows, Tab
 * moves into it; arrows move between its buttons.
 */
export function SelectionToolbar({
  container,
  onQuote,
  onNewChat,
}: {
  container: RefObject<HTMLElement | null>;
  onQuote: (text: string) => void;
  /** Absent when no new chat can be started (the assistant is gone). */
  onNewChat?: ((text: string) => void) | undefined;
}) {
  const { t, dir } = useI18n();
  const toast = useToast();
  const [selected, setSelected] = useState<Selected | null>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const open = selected !== null;

  const close = useCallback(() => {
    setSelected(null);
  }, []);

  // Shows after the mouse button or a key is released: not while a selection is still being dragged.
  useEffect(() => {
    const show = (event: Event) => {
      if (toolbar.current?.contains(event.target as Node)) return;
      // Esc has just closed the toolbar and Tab moves into it: neither selects anything.
      if (event instanceof KeyboardEvent && (event.key === 'Escape' || event.key === 'Tab')) return;
      // A click inside a selection clears it only after mouseup.
      window.setTimeout(() => {
        setSelected(readSelection(container.current));
      }, 0);
    };
    const changed = () => {
      setSelected((current) => {
        if (current === null) return current;
        const next = readSelection(container.current);
        return next === null ? null : { ...current, ...next };
      });
    };
    document.addEventListener('mouseup', show);
    document.addEventListener('keyup', show);
    document.addEventListener('selectionchange', changed);
    return () => {
      document.removeEventListener('mouseup', show);
      document.removeEventListener('keyup', show);
      document.removeEventListener('selectionchange', changed);
    };
  }, [container]);

  useEffect(() => {
    if (!open) return;
    const onScroll = () => {
      close();
    };
    const onPointerDown = (event: Event) => {
      if (!(toolbar.current?.contains(event.target as Node) ?? false)) close();
    };
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      const inside = toolbar.current?.contains(document.activeElement) ?? false;
      if (event.key === 'Escape') {
        // Esc closes the toolbar only, not the source panel beside the chat too.
        event.preventDefault();
        close();
        if (inside) returnFocus.current?.focus();
      } else if (event.key === 'Tab' && !event.shiftKey && !inside) {
        // The keyboard way into the toolbar: the selection itself has no focusable element.
        event.preventDefault();
        returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        toolbar.current?.querySelector('button')?.focus();
      }
    };
    window.addEventListener('scroll', onScroll, true);
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('scroll', onScroll, true);
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, close]);

  if (selected === null) return null;

  const finish = () => {
    document.getSelection()?.removeAllRanges();
    close();
  };
  const copy = () => {
    const text = selected.text;
    finish();
    returnFocus.current?.focus();
    const clipboard = (navigator as Partial<Navigator>).clipboard;
    const failed = () => toast({ title: t('chat.selection.copyFailed'), status: 'error', duration: 3000 });
    if (clipboard === undefined) {
      failed();
      return;
    }
    clipboard
      .writeText(text)
      .then(() => {
        if (!toast.isActive(COPIED_TOAST_ID)) {
          toast({ id: COPIED_TOAST_ID, title: t('chat.copied'), status: 'success', duration: 1500 });
        }
      })
      .catch(failed);
  };
  const quote = () => {
    const text = selected.text;
    finish();
    onQuote(text);
  };
  const newChat =
    onNewChat === undefined
      ? undefined
      : () => {
          const text = selected.text;
          finish();
          onNewChat(text);
        };

  const onToolbarKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    const buttons = Array.from(toolbar.current?.querySelectorAll('button') ?? []);
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (at === -1) return;
    event.preventDefault();
    // The buttons run along the reading direction: in Arabic the next one is on the left.
    const forward = dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
    const step = event.key === forward ? 1 : -1;
    buttons[(at + step + buttons.length) % buttons.length]?.focus();
  };

  const left = Math.min(Math.max(selected.x, 160), window.innerWidth - 160);
  return (
    <Portal>
      <Box
        ref={toolbar}
        role="toolbar"
        aria-label={t('chat.selection.toolbar')}
        aria-orientation="horizontal"
        data-testid="selection-toolbar"
        position="fixed"
        left={`${left}px`}
        top={`${selected.y}px`}
        transform={selected.below ? 'translateX(-50%)' : 'translate(-50%, -100%)'}
        zIndex="popover"
        bg="bg.surface"
        borderWidth="1px"
        borderColor="border.subtle"
        borderRadius="lg"
        boxShadow="lg"
        p={1}
        onKeyDown={onToolbarKeyDown}
        // Pressing a button must not clear the selection before the button reads it.
        onMouseDown={(event) => {
          event.preventDefault();
        }}
      >
        <HStack spacing={0.5}>
          {newChat !== undefined && (
            <Button size="sm" variant="ghost" leftIcon={<ChatBubbleIcon boxSize={4} />} onClick={newChat}>
              {t('chat.selection.newChat')}
            </Button>
          )}
          <Button size="sm" variant="ghost" leftIcon={<QuoteIcon boxSize={4} />} onClick={quote}>
            {t('chat.selection.quote')}
          </Button>
          <Button size="sm" variant="ghost" leftIcon={<CopyIcon boxSize={4} />} onClick={copy}>
            {t('chat.copy')}
          </Button>
        </HStack>
      </Box>
    </Portal>
  );
}

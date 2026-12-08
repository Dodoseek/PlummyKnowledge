import {
  Box,
  Drawer,
  DrawerBody,
  DrawerCloseButton,
  DrawerContent,
  DrawerFooter,
  DrawerHeader,
  DrawerOverlay,
  Flex,
  Heading,
  IconButton,
  Link,
  useBreakpointValue,
} from '@chakra-ui/react';
import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type RefObject,
} from 'react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { CloseIcon, OpenInNewIcon } from '../../shared/components/icons';
import { viewerPath, type SourceAddress } from '../chat/chatApi';
import { SourceContent } from './SourceViewerPage';
import {
  clampSourcePanelWidth,
  DEFAULT_SOURCE_PANEL_WIDTH,
  MAX_SOURCE_PANEL_WIDTH,
  MIN_SOURCE_PANEL_WIDTH,
  readSourcePanelWidth,
  writeSourcePanelWidth,
} from './sourcePanelPreference';

/** How long the panel takes to open or close; the chat column narrows or widens with it. */
export const SOURCE_PANEL_TRANSITION_MS = 240;
/** The easing of the sidebar, so that both move alike. */
const MOTION = `${String(SOURCE_PANEL_TRANSITION_MS)}ms cubic-bezier(0.2, 0, 0, 1)`;
/** The narrowest panel, and the narrowest chat column left beside it. */
const PANEL_MIN = 320;
const CHAT_MIN = 380;
/** Without motion when the system asks for less of it. */
const REDUCED_MOTION = { '@media (prefers-reduced-motion: reduce)': { transition: 'none' } };
/** One arrow key press on the resize handle. */
const KEY_STEP = 0.02;

/** The panel's width: a share of the page beside the sidebar, within the limits of the panel and the chat. */
function panelWidth(share: number): string {
  return `clamp(${String(PANEL_MIN)}px, ${(share * 100).toFixed(1)}%, calc(100% - ${String(CHAT_MIN)}px))`;
}

function pathOf(address: SourceAddress): string | null {
  return viewerPath({
    document_id: address.documentId,
    document_version_id: address.versionId,
    chunk_id: address.chunkId,
  });
}

function OpenSeparately({ path, onClose }: { path: string; onClose: () => void }) {
  const { t } = useI18n();
  return (
    <Link
      as={RouterLink}
      to={path}
      display="inline-flex"
      alignItems="center"
      gap={1.5}
      fontWeight={700}
      color="fg.accent"
      onClick={onClose}
    >
      {t('viewer.openSeparately')}
      <OpenInNewIcon boxSize={4} aria-hidden />
    </Link>
  );
}

/** The panel over the chat where the two do not fit side by side: full screen on a phone. */
function SourceDrawer({
  open,
  shown,
  onClose,
}: {
  open: boolean;
  shown: SourceAddress | null;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const size = useBreakpointValue({ base: 'full', md: 'md' }, { fallback: 'md' }) ?? 'md';
  const path = shown === null ? null : pathOf(shown);
  return (
    <Drawer isOpen={open} onClose={onClose} placement="end" size={size}>
      <DrawerOverlay bg="blackAlpha.300" />
      <DrawerContent bg="bg.surface" data-testid="source-panel">
        <DrawerCloseButton aria-label={t('viewer.close')} top={4} insetEnd={4} color="fg.muted" />
        <DrawerHeader
          as="h2"
          fontFamily="heading"
          fontWeight={600}
          fontSize="20px"
          borderBottomWidth="1px"
          borderColor="border.subtle"
          mx={5}
          px={0}
          pt={5}
          pb={3}
        >
          {t('viewer.source')}
        </DrawerHeader>
        <DrawerBody px={5} py={4}>
          {shown !== null && <SourceContent {...shown} />}
        </DrawerBody>
        {path !== null && (
          <DrawerFooter
            justifyContent="flex-start"
            borderTopWidth="1px"
            borderColor="border.subtle"
            mx={5}
            px={0}
            py={3}
          >
            <OpenSeparately path={path} onClose={onClose} />
          </DrawerFooter>
        )}
      </DrawerContent>
    </Drawer>
  );
}

interface SourceSplitProps {
  /** The cited passage in the panel; null closes it. The backend checks access on every open. */
  address: SourceAddress | null;
  onClose: () => void;
  /** The link that opened the panel: the focus goes back to it when the panel closes. */
  opener: RefObject<HTMLElement | null>;
  /** The chat column starts and stops changing width while the panel is resized. */
  onResizeStart?: () => void;
  onResizeEnd?: () => void;
  /** The chat column. */
  children: ReactNode;
}

/**
 * The chat with the cited passage beside it. Where both fit (from the `lg` breakpoint: 992px leave 732px beside
 * the expanded sidebar), the panel takes its own column at the inline end — on the left in Arabic — and the chat
 * column narrows instead of being covered; its width can be dragged and is remembered. On a narrower screen the
 * panel opens over the chat, full screen on a phone.
 */
export function SourceSplit({
  address,
  onClose,
  opener,
  onResizeStart,
  onResizeEnd,
  children,
}: SourceSplitProps) {
  const { t, dir } = useI18n();
  const split = useBreakpointValue({ base: false, lg: true }, { ssr: false }) ?? true;
  const open = address !== null;
  const headingId = useId();

  // The last passage stays in the panel while it slides away.
  const [shown, setShown] = useState(address);
  if (address !== null && address !== shown) setShown(address);
  useEffect(() => {
    if (open || shown === null) return;
    const timer = window.setTimeout(() => {
      setShown(null);
    }, SOURCE_PANEL_TRANSITION_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [open, shown]);

  const [share, setShare] = useState(readSourcePanelWidth);
  const latestShare = useRef(share);
  const [dragging, setDragging] = useState(false);
  const keyResize = useRef(0);
  const row = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  const resize = (next: number) => {
    latestShare.current = next;
    setShare(next);
  };

  // A passage opened beside the chat takes the focus, as it would in a dialog (the drawer does it by itself).
  useEffect(() => {
    if (split && address !== null) closeButton.current?.focus({ preventScroll: true });
  }, [split, address]);

  // Closed: the focus goes back to the link that opened the panel, unless it has moved elsewhere meanwhile.
  const wasOpen = useRef(open);
  useEffect(() => {
    if (split && wasOpen.current && !open) {
      const active = document.activeElement;
      const lost = active === null || active === document.body || (panel.current?.contains(active) ?? false);
      const target = opener.current;
      if (lost && target?.isConnected === true) target.focus({ preventScroll: true });
    }
    wasOpen.current = open;
  }, [split, open, opener]);

  // Esc closes the panel, unless a menu, a dialog or the selection toolbar used it first (on `window`, after them).
  useEffect(() => {
    if (!split || !open) return;
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
      const above = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]';
      if (event.target instanceof Element && event.target.closest(above) !== null) return;
      onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [split, open, onClose]);

  useEffect(
    () => () => {
      window.clearTimeout(keyResize.current);
    },
    [],
  );

  /** The share of the row at a pointer position, within the limits of the panel and the chat. */
  const shareAt = (clientX: number): number | null => {
    const box = row.current?.getBoundingClientRect();
    if (box === undefined || box.width <= 0) return null;
    const raw = (dir === 'rtl' ? clientX - box.left : box.right - clientX) / box.width;
    const low = Math.max(MIN_SOURCE_PANEL_WIDTH, PANEL_MIN / box.width);
    const high = Math.min(MAX_SOURCE_PANEL_WIDTH, (box.width - CHAT_MIN) / box.width);
    return Math.max(low, Math.min(raw, high));
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    // No text selection while dragging.
    event.preventDefault();
    // The drag goes on over the chat; an engine without pointer capture (or a pointer already gone) still resizes
    // while the pointer stays on the handle.
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // Not captured.
    }
    // A key press just before must not end this drag's hold on the chat.
    window.clearTimeout(keyResize.current);
    setDragging(true);
    onResizeStart?.();
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    const next = shareAt(event.clientX);
    if (next !== null) resize(next);
  };
  const onPointerEnd = () => {
    if (!dragging) return;
    setDragging(false);
    writeSourcePanelWidth(latestShare.current);
    onResizeEnd?.();
  };
  /** A width set at once (a key, a double click): the chat keeps its place while the panel moves there. */
  const resizeTo = (next: number) => {
    onResizeStart?.();
    resize(clampSourcePanelWidth(next));
    writeSourcePanelWidth(latestShare.current);
    window.clearTimeout(keyResize.current);
    keyResize.current = window.setTimeout(() => {
      onResizeEnd?.();
    }, SOURCE_PANEL_TRANSITION_MS + 100);
  };
  const onHandleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const wider = dir === 'rtl' ? 'ArrowRight' : 'ArrowLeft';
    const narrower = dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
    const next =
      event.key === wider
        ? share + KEY_STEP
        : event.key === narrower
          ? share - KEY_STEP
          : event.key === 'Home'
            ? MIN_SOURCE_PANEL_WIDTH
            : event.key === 'End'
              ? MAX_SOURCE_PANEL_WIDTH
              : null;
    if (next === null) return;
    event.preventDefault();
    resizeTo(next);
  };

  const width = panelWidth(share);
  const motion = (property: string) => (dragging ? 'none' : `${property} ${MOTION}`);
  const path = shown === null ? null : pathOf(shown);

  return (
    <Flex ref={row} flex="1" minH={0} minW={0} position="relative" overflow="clip">
      <Flex direction="column" flex="1" minH={0} minW={0}>
        {children}
      </Flex>
      {split ? (
        <>
          {/* Holds the panel's place in the row: the chat column narrows instead of being covered. */}
          <Box
            flexShrink={0}
            w={open ? width : '0px'}
            transition={motion('width')}
            sx={REDUCED_MOTION}
            aria-hidden
            data-state={open ? 'open' : 'closed'}
            data-testid="source-panel-space"
          />
          <Flex
            ref={panel}
            as="aside"
            aria-labelledby={headingId}
            {...(!open && { 'aria-hidden': true })}
            position="absolute"
            top={0}
            bottom={0}
            insetEnd={0}
            w={width}
            direction="column"
            bg="bg.surface"
            borderStartWidth="1px"
            borderColor="border.subtle"
            transform={open ? 'none' : `translateX(${dir === 'rtl' ? '-100%' : '100%'})`}
            transition={motion('transform')}
            sx={REDUCED_MOTION}
            visibility={shown === null ? 'hidden' : 'visible'}
          >
            {shown !== null && (
              <Flex direction="column" flex="1" minH={0} data-testid="source-panel">
                <Box
                  role="separator"
                  aria-orientation="vertical"
                  aria-label={t('viewer.resize')}
                  aria-valuemin={Math.round(MIN_SOURCE_PANEL_WIDTH * 100)}
                  aria-valuemax={Math.round(MAX_SOURCE_PANEL_WIDTH * 100)}
                  aria-valuenow={Math.round(share * 100)}
                  tabIndex={0}
                  position="absolute"
                  top={0}
                  bottom={0}
                  insetStart="-5px"
                  w="9px"
                  zIndex={1}
                  cursor="col-resize"
                  outline="none"
                  {...(dragging && { 'data-dragging': '' })}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerEnd}
                  onPointerCancel={onPointerEnd}
                  onKeyDown={onHandleKeyDown}
                  onDoubleClick={() => {
                    resizeTo(DEFAULT_SOURCE_PANEL_WIDTH);
                  }}
                  sx={{
                    touchAction: 'none',
                    '&::before': {
                      content: '""',
                      position: 'absolute',
                      top: 0,
                      bottom: 0,
                      insetInlineStart: '3px',
                      width: '3px',
                      borderRadius: 'full',
                      bg: 'transparent',
                      transition: 'background-color 120ms ease-out',
                    },
                    '&:hover::before, &:focus-visible::before, &[data-dragging]::before': { bg: 'brand.400' },
                  }}
                  data-testid="source-panel-resize"
                />
                <Flex
                  align="center"
                  justify="space-between"
                  gap={2}
                  ps={5}
                  pe={3}
                  py={1.5}
                  borderBottomWidth="1px"
                  borderColor="border.subtle"
                  flexShrink={0}
                >
                  <Heading as="h2" id={headingId} size="sm" fontWeight={600}>
                    {t('viewer.source')}
                  </Heading>
                  <IconButton
                    ref={closeButton}
                    aria-label={t('viewer.close')}
                    icon={<CloseIcon boxSize={4} />}
                    size="sm"
                    variant="ghost"
                    borderRadius="full"
                    color="fg.muted"
                    onClick={onClose}
                  />
                </Flex>
                {/* Another passage starts at its top. */}
                <Box
                  key={`${shown.documentId}/${shown.versionId}/${shown.chunkId}`}
                  flex="1"
                  minH={0}
                  overflowY="auto"
                  px={5}
                  py={4}
                >
                  <SourceContent {...shown} />
                </Box>
                {path !== null && (
                  <Box flexShrink={0} borderTopWidth="1px" borderColor="border.subtle" mx={5} py={3}>
                    <OpenSeparately path={path} onClose={onClose} />
                  </Box>
                )}
              </Flex>
            )}
          </Flex>
        </>
      ) : (
        <SourceDrawer open={open} shown={shown} onClose={onClose} />
      )}
    </Flex>
  );
}

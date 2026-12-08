import { useCallback, useEffect, useRef, type RefObject } from 'react';

/** Blocks of the transcript that can hold the reading place: a long answer is several of them. */
const BLOCKS =
  'p, li, pre, blockquote, table, h1, h2, h3, h4, h5, h6, [data-testid="question"], [data-testid="citation-card"]';

function pickAnchor(root: HTMLElement, preferred: Element | null): Element | null {
  const view = root.getBoundingClientRect();
  const visible = (element: Element) => {
    const box = element.getBoundingClientRect();
    return box.bottom > view.top && box.top < view.bottom;
  };
  if (preferred !== null && root.contains(preferred) && visible(preferred)) return preferred;
  for (const element of root.querySelectorAll(BLOCKS)) {
    if (element.getBoundingClientRect().bottom > view.top) return element;
  }
  return null;
}

/**
 * Keeps the place being read in the chat while its column changes width (the source panel opens, closes or is
 * resized): the text wraps anew and would otherwise slide up or down. The anchor — the clicked link, or the
 * first block at the top of the view — stays at the same height for `ms`, or until `release`. Scrolling by the
 * user ends it at once.
 */
export function useScrollAnchor(scroller: RefObject<HTMLElement | null>) {
  const frame = useRef(0);
  const stopListening = useRef<() => void>(() => undefined);

  const release = useCallback(() => {
    cancelAnimationFrame(frame.current);
    frame.current = 0;
    stopListening.current();
    stopListening.current = () => undefined;
  }, []);

  const hold = useCallback(
    (preferred: Element | null = null, ms?: number) => {
      release();
      const root = scroller.current;
      if (root === null) return;
      const anchor = pickAnchor(root, preferred);
      if (anchor === null) return;
      const offset = anchor.getBoundingClientRect().top - root.getBoundingClientRect().top;
      const until = ms === undefined ? Infinity : performance.now() + ms;
      const step = (now: number) => {
        if (!anchor.isConnected || now > until) {
          release();
          return;
        }
        const drift = anchor.getBoundingClientRect().top - root.getBoundingClientRect().top - offset;
        if (Math.abs(drift) >= 1) root.scrollTop += drift;
        frame.current = requestAnimationFrame(step);
      };
      frame.current = requestAnimationFrame(step);
      const options = { capture: true, passive: true } as const;
      window.addEventListener('wheel', release, options);
      window.addEventListener('touchmove', release, options);
      stopListening.current = () => {
        window.removeEventListener('wheel', release, options);
        window.removeEventListener('touchmove', release, options);
      };
    },
    [scroller, release],
  );

  useEffect(() => release, [release]);

  return { hold, release };
}

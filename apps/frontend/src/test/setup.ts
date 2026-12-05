import '@testing-library/jest-dom/vitest';

import { cleanup, configure } from '@testing-library/react';
import { afterEach } from 'vitest';

import { DESKTOP_WIDTH, setViewportWidth, viewportWidth } from './viewport';

/**
 * jsdom does not implement matchMedia. Chakra UI uses it for the color mode (`prefers-color-scheme`, never
 * matched here) and for breakpoints: width queries are evaluated against a virtual viewport, desktop by
 * default; `setViewportWidth` emulates a phone.
 */
function toPx(value: string, unit: string): number {
  return unit === 'em' || unit === 'rem' ? Number(value) * 16 : Number(value);
}

function matchesWidth(query: string): boolean {
  if (!query.includes('width')) return false;
  for (const [, kind, value = '0', unit = 'px'] of query.matchAll(
    /(min|max)-width:\s*([\d.]+)(px|em|rem)/g,
  )) {
    const limit = toPx(value, unit);
    const width = viewportWidth();
    if (kind === 'min' ? width < limit : width > limit) return false;
  }
  return true;
}

Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string): MediaQueryList => ({
    matches: matchesWidth(query),
    media: query,
    onchange: null,
    // Legacy API still called by some libraries.
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    addListener: () => undefined,
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }),
});

// findBy*/waitFor give up after 1 s by default: with the test files running in parallel, a slow render of a
// page with many requests passed or failed by chance (audit QA-01). 5 s is still well below testTimeout.
configure({ asyncUtilTimeout: 5000 });

// jsdom has no layout, so no scrolling; the chat scrolls to the newest message.
Element.prototype.scrollIntoView = () => undefined;
// Chakra UI menus scroll their list back to the top when they close.
Element.prototype.scrollTo = () => undefined;

afterEach(() => {
  cleanup();
  setViewportWidth(DESKTOP_WIDTH);
  try {
    window.localStorage.clear();
  } catch {
    // Not available.
  }
});

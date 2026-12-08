import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { useScrollAnchor } from './useScrollAnchor';

const nextFrame = () =>
  new Promise<void>((resolve) => {
    requestAnimationFrame(() => {
      resolve();
    });
  });

/**
 * jsdom has no layout: a scrolling box at 100–600px with blocks whose places the test moves, as wrapping text
 * would. Scrolling moves the blocks up by as much.
 */
function layout(tops: number[]) {
  const root = document.createElement('div');
  const blocks = tops.map(() => root.appendChild(document.createElement('p')));
  const place = { scrollTop: 0, shift: 0 };
  root.getBoundingClientRect = () => DOMRect.fromRect({ x: 0, y: 100, width: 600, height: 500 });
  blocks.forEach((block, index) => {
    block.getBoundingClientRect = () =>
      DOMRect.fromRect({
        x: 0,
        y: (tops[index] ?? 0) + place.shift - place.scrollTop,
        width: 600,
        height: 40,
      });
  });
  Object.defineProperty(root, 'scrollTop', {
    get: () => place.scrollTop,
    set: (value: number) => {
      place.scrollTop = value;
    },
  });
  document.body.append(root);
  return { root, blocks, place };
}

afterEach(() => {
  document.body.replaceChildren();
});

describe('useScrollAnchor', () => {
  it('keeps the given element at its height while the text above it wraps anew', async () => {
    const { root, blocks, place } = layout([120, 300]);
    const { result } = renderHook(() => useScrollAnchor({ current: root }));
    result.current.hold(blocks[1] ?? null, 1000);
    place.shift = 40; // the column narrowed: everything moved down
    await nextFrame();
    expect(place.scrollTop).toBe(40);
    expect(blocks[1]?.getBoundingClientRect().top).toBe(300);
    result.current.release();
  });

  it('holds the first block at the top of the view without a given element, until released', async () => {
    // The first block is above the view, the second one crosses its top edge.
    const { root, place } = layout([20, 90, 400]);
    const { result } = renderHook(() => useScrollAnchor({ current: root }));
    result.current.hold();
    place.shift = 25;
    await nextFrame();
    expect(place.scrollTop).toBe(25);
    result.current.release();
    place.shift = 60;
    await nextFrame();
    expect(place.scrollTop).toBe(25);
  });

  it('lets go as soon as the user scrolls', async () => {
    const { root, blocks, place } = layout([200]);
    const { result } = renderHook(() => useScrollAnchor({ current: root }));
    result.current.hold(blocks[0] ?? null);
    window.dispatchEvent(new WheelEvent('wheel', { deltaY: 100 }));
    place.shift = 50;
    await nextFrame();
    expect(place.scrollTop).toBe(0);
  });

  it('does nothing without the scrolling box or anything to hold', async () => {
    const { result } = renderHook(() => useScrollAnchor({ current: null }));
    expect(() => {
      result.current.hold();
    }).not.toThrow();
    const { root, place } = layout([]);
    const held = renderHook(() => useScrollAnchor({ current: root }));
    held.result.current.hold();
    await nextFrame();
    expect(place.scrollTop).toBe(0);
  });
});

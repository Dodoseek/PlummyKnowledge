import { describe, expect, it, vi } from 'vitest';

import {
  DEFAULT_SOURCE_PANEL_WIDTH,
  MAX_SOURCE_PANEL_WIDTH,
  MIN_SOURCE_PANEL_WIDTH,
  readSourcePanelWidth,
  writeSourcePanelWidth,
} from './sourcePanelPreference';

const KEY = 'plummy.ui.sourcePanelWidth';

describe('source panel width', () => {
  it('starts at the default and reads back what was written', () => {
    expect(readSourcePanelWidth()).toBe(DEFAULT_SOURCE_PANEL_WIDTH);
    writeSourcePanelWidth(0.5);
    expect(window.localStorage.getItem(KEY)).toBe('0.500');
    expect(readSourcePanelWidth()).toBe(0.5);
  });

  it('keeps a stored width within the limits and ignores what is not a number', () => {
    window.localStorage.setItem(KEY, '0.95');
    expect(readSourcePanelWidth()).toBe(MAX_SOURCE_PANEL_WIDTH);
    window.localStorage.setItem(KEY, '0.01');
    expect(readSourcePanelWidth()).toBe(MIN_SOURCE_PANEL_WIDTH);
    for (const value of ['wide', '', 'Infinity']) {
      window.localStorage.setItem(KEY, value);
      expect(readSourcePanelWidth()).toBe(DEFAULT_SOURCE_PANEL_WIDTH);
    }
    writeSourcePanelWidth(2);
    expect(window.localStorage.getItem(KEY)).toBe('0.700');
  });

  it('works without browser storage (private mode, blocked site data)', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    expect(readSourcePanelWidth()).toBe(DEFAULT_SOURCE_PANEL_WIDTH);
    expect(() => {
      writeSourcePanelWidth(0.5);
    }).not.toThrow();
  });
});

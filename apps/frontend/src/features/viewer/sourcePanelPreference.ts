/**
 * The width of the source panel beside the chat, as a share of the page next to the sidebar: a UI preference in
 * browser storage (no session data), like the collapsed sidebar. Storage may be unavailable (private mode,
 * blocked site data): the panel then opens at the default width.
 */
const KEY = 'plummy.ui.sourcePanelWidth';

export const DEFAULT_SOURCE_PANEL_WIDTH = 0.42;
export const MIN_SOURCE_PANEL_WIDTH = 0.25;
export const MAX_SOURCE_PANEL_WIDTH = 0.7;

export function clampSourcePanelWidth(value: number): number {
  return Math.min(MAX_SOURCE_PANEL_WIDTH, Math.max(MIN_SOURCE_PANEL_WIDTH, value));
}

export function readSourcePanelWidth(): number {
  try {
    const stored = window.localStorage.getItem(KEY);
    const value = stored === null ? Number.NaN : Number.parseFloat(stored);
    return Number.isFinite(value) ? clampSourcePanelWidth(value) : DEFAULT_SOURCE_PANEL_WIDTH;
  } catch {
    return DEFAULT_SOURCE_PANEL_WIDTH;
  }
}

export function writeSourcePanelWidth(value: number): void {
  try {
    window.localStorage.setItem(KEY, clampSourcePanelWidth(value).toFixed(3));
  } catch {
    // Not remembered; nothing else depends on it.
  }
}

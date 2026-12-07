/**
 * Whether the desktop sidebar is collapsed: a UI preference in browser storage (no session data), like the
 * dismissed release notice. Storage may be unavailable (private mode, blocked site data): the sidebar is then expanded.
 */
const KEY = 'plummy.ui.sidebar';

export function readSidebarCollapsed(): boolean {
  try {
    return window.localStorage.getItem(KEY) === 'collapsed';
  } catch {
    return false;
  }
}

export function writeSidebarCollapsed(collapsed: boolean): void {
  try {
    window.localStorage.setItem(KEY, collapsed ? 'collapsed' : 'expanded');
  } catch {
    // Not remembered; nothing else depends on it.
  }
}

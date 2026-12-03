/**
 * Whether the desktop sidebar is collapsed: the only thing the app keeps in browser storage (a UI preference,
 * no session data). Storage may be unavailable (private mode, blocked site data): the sidebar is then expanded.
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

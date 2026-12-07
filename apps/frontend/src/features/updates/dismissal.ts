/**
 * The newest release whose notice the administrator closed, so the banner stays away until a newer one comes.
 * A UI preference in browser storage (no session data); unavailable storage only means the banner comes back.
 */
const KEY = 'plummy.ui.updateDismissed';

export function readDismissedVersion(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function writeDismissedVersion(version: string): void {
  try {
    window.localStorage.setItem(KEY, version);
  } catch {
    // Not remembered: the banner shows again on the next visit.
  }
}

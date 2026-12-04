/**
 * The language chosen in this browser (ADR-029 §3): only a language tag, no personal or session data. Storage
 * may be unavailable (private mode, blocked site data): the browser's languages are used then.
 */
const KEY = 'plummy.locale';

export function readStoredLocale(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function writeStoredLocale(tag: string): void {
  try {
    window.localStorage.setItem(KEY, tag);
  } catch {
    // Not remembered; the server keeps the choice of a signed-in user.
  }
}

/** The browser's preferred languages: the list it sends as `Accept-Language`. */
export function browserLanguages(): readonly string[] {
  if (typeof navigator === 'undefined') return [];
  if (navigator.languages.length > 0) return navigator.languages;
  return navigator.language ? [navigator.language] : [];
}

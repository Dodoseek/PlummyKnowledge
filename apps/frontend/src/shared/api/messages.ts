import type { Lookup } from '../../i18n/context';
import type { ApiError } from './errors';

/**
 * User-facing messages by backend error `code` (API_CONTRACTS.md §1.5, ADR-029 §5): the catalog key is
 * `error.<code>`. The UI branches on `code`, never on `detail`; unknown codes fall back to the backend's safe
 * `detail`/`title` (English).
 */
export function messageFor(error: ApiError, lookup: Lookup): string {
  if (error.code !== undefined) {
    const message = lookup(`error.${error.code}`);
    if (message !== undefined) return message;
  }
  return error.messageKey !== undefined
    ? (lookup(error.messageKey, error.messageParams) ?? error.message)
    : error.message;
}

/**
 * Messages for `/login?error=<code>`: the identity provider callback (ADR-026) redirects here on refusal.
 * Unknown codes are not shown verbatim — the parameter comes from the address bar.
 */
export function signInErrorMessage(code: string | null, lookup: Lookup): string | undefined {
  if (code === null || code === '') return undefined;
  return lookup(`signInError.${code}`) ?? lookup('signInError.oidc_failed');
}

/** The message of a field error: by its `code` when the catalog has it, else the backend's text. */
export function fieldErrorMessage(item: { code: string; message: string }, lookup: Lookup): string {
  return lookup(`fieldError.${item.code}`) ?? item.message;
}

/** Field errors keyed by the last path segment (`body.admin.password` → `password`). */
export function fieldErrorsByName(error: ApiError | undefined, lookup: Lookup): Record<string, string> {
  const result: Record<string, string> = {};
  for (const item of error?.fieldErrors ?? []) {
    const name = item.field.split('.').at(-1);
    if (name !== undefined && !(name in result)) {
      result[name] = fieldErrorMessage(item, lookup);
    }
  }
  return result;
}

import type { SerializedError } from '@reduxjs/toolkit';
import type { FetchBaseQueryError } from '@reduxjs/toolkit/query';

/**
 * Normalized API error for the UI. Built from RTK Query errors and the backend error format
 * (RFC 9457 problem+json, API_CONTRACTS.md §1.5).
 */
export interface ApiError {
  kind: 'http' | 'network' | 'timeout' | 'parse' | 'unknown';
  /** HTTP status for `kind: 'http'`. */
  status?: number;
  /** Machine-readable backend code, e.g. `not_found`, `validation_error`. */
  code?: string;
  /** Human-readable message that is safe to show (English: the backend's `detail` or a client fallback). */
  message: string;
  /** Catalog key of a client-side message (no backend `code`), translated by `messageFor` (ADR-029). */
  messageKey?: string;
  messageParams?: Readonly<Record<string, string | number>>;
  /** Backend correlation ID (`X-Request-ID`) to quote in bug reports. */
  correlationId?: string;
  /** Field errors of `validation_error` (`field` like `body.admin.password`). */
  fieldErrors?: FieldError[];
}

export interface FieldError {
  field: string;
  code: string;
  message: string;
}

interface ProblemDetails {
  title?: unknown;
  detail?: unknown;
  code?: unknown;
  correlation_id?: unknown;
  errors?: unknown;
}

function parseFieldErrors(value: unknown): FieldError[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!isRecord(item)) return [];
    const field = asString(item.field);
    const code = asString(item.code);
    const message = asString(item.message);
    return field !== undefined && code !== undefined && message !== undefined
      ? [{ field, code, message }]
      : [];
  });
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const asString = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() !== '' ? value : undefined;

function isFetchBaseQueryError(error: unknown): error is FetchBaseQueryError {
  return isRecord(error) && 'status' in error;
}

/** An HTTP error response with a problem+json body (or none). */
export function fromHttpStatus(status: number, data: unknown): ApiError {
  const problem: ProblemDetails = isRecord(data) ? data : {};
  const code = asString(problem.code);
  const correlationId = asString(problem.correlation_id);
  const fieldErrors = parseFieldErrors(problem.errors);
  const detail = asString(problem.detail) ?? asString(problem.title);
  const fallback =
    status >= 500
      ? { message: 'The server failed to process the request.', messageKey: 'error.serverFailed' }
      : {
          message: `Request failed with status ${String(status)}.`,
          messageKey: 'error.requestFailedStatus',
          messageParams: { status },
        };
  return {
    kind: 'http',
    status,
    ...(detail !== undefined ? { message: detail } : fallback),
    ...(code !== undefined && { code }),
    ...(correlationId !== undefined && { correlationId }),
    ...(fieldErrors.length > 0 && { fieldErrors }),
  };
}

export function toApiError(error: FetchBaseQueryError | SerializedError | undefined): ApiError {
  if (error === undefined) {
    return { kind: 'unknown', message: 'Unknown error.', messageKey: 'error.unknown' };
  }
  if (!isFetchBaseQueryError(error)) {
    return error.message !== undefined
      ? { kind: 'unknown', message: error.message }
      : { kind: 'unknown', message: 'Unexpected application error.', messageKey: 'error.unexpected' };
  }
  switch (error.status) {
    case 'FETCH_ERROR':
      return {
        kind: 'network',
        message: 'Cannot reach the server. Check your connection and try again.',
        messageKey: 'error.network',
      };
    case 'TIMEOUT_ERROR':
      return { kind: 'timeout', message: 'The server did not respond in time.', messageKey: 'error.timeout' };
    case 'PARSING_ERROR':
      return fromHttpStatus(error.originalStatus, undefined);
    case 'CUSTOM_ERROR':
      return { kind: 'unknown', message: error.error };
    default:
      return fromHttpStatus(error.status, error.data);
  }
}

import type { LimitScope, UsageLimit } from './usageApi';

/** The thresholds offered by default (API_CONTRACTS §2.19); a limit's own ones are offered too. */
export const DEFAULT_THRESHOLDS = [50, 80, 100];
/** The largest amount the API accepts: 10¹² with at most 6 decimals. */
const MAX_AMOUNT = 10n ** 12n;

/** What a new limit is set on when the dialog is opened from a row: the scope is not asked again. */
export interface LimitTarget {
  scope: LimitScope;
  scopeId: string | null;
  name: string;
}

/** "1000.000000000000" → "1000", "12.500000000000" → "12.5": the stored amount as a person typed it. */
export function plainAmount(value: string): string {
  if (!value.includes('.')) return value;
  return value.replace(/0+$/, '').replace(/\.$/, '');
}

/**
 * The amount typed in the form as the API takes it, or `null` when the API would refuse it. A comma is accepted as
 * the decimal separator (as in Russian).
 */
export function parseAmount(input: string): string | null {
  const value = input.trim().replace(/\s/g, '').replace(',', '.');
  const match = /^(\d{1,13})(?:\.(\d{1,6}))?$/.exec(value);
  if (match === null) return null;
  const whole = match[1] ?? '0';
  const fraction = (match[2] ?? '').padEnd(6, '0');
  const micros = BigInt(whole) * 1_000_000n + BigInt(fraction);
  if (micros === 0n || micros > MAX_AMOUNT * 1_000_000n) return null;
  return `${BigInt(whole).toString()}${match[2] === undefined ? '' : `.${match[2]}`}`;
}

/** The thresholds a form offers: the defaults and whatever the limit already has. */
export function thresholdChoices(limit: UsageLimit | undefined): number[] {
  return [...new Set([...DEFAULT_THRESHOLDS, ...(limit?.thresholds ?? [])])].sort((a, b) => a - b);
}

/** Whether a limit already exists for this scope and object: the API allows one (`409 usage_limit_exists`). */
export function hasLimit(limits: UsageLimit[], scope: LimitScope, scopeId: string | null): boolean {
  return limits.some((limit) => limit.scope === scope && limit.scope_id === scopeId);
}

/** A price per million tokens as the API takes it (0 to 1 000 000, at most 6 decimals), or `null`. */
export function parsePrice(input: string): string | null {
  const value = input.trim().replace(/\s/g, '').replace(',', '.');
  const match = /^(\d{1,7})(?:\.(\d{1,6}))?$/.exec(value);
  if (match === null) return null;
  const whole = BigInt(match[1] ?? '0');
  if (whole > 1_000_000n || (whole === 1_000_000n && /[1-9]/.test(match[2] ?? ''))) return null;
  return `${whole.toString()}${match[2] === undefined ? '' : `.${match[2]}`}`;
}

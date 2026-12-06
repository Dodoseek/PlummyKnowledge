import type { Money, UsageTotals } from './usageApi';

const DECIMAL = /^-?\d+(\.\d+)?$/;

/** A decimal string of the API in a form `Intl.NumberFormat` reads exactly; anything else counts as zero. */
function decimal(value: Money): `${number}` {
  return (DECIMAL.test(value) ? value : '0') as `${number}`;
}

/** Below one cent, but not zero: worth more digits than cents ("$0.00000014"). */
function isFraction(value: Money): boolean {
  const digits = decimal(value).replace('-', '');
  const [whole = '0', fraction = ''] = digits.split('.');
  return /^0+$/.test(whole) && /^0{2}/.test(fraction.padEnd(2, '0')) && /[1-9]/.test(fraction);
}

/**
 * Money in USD from its decimal string, without a float: cents as usual, two significant digits below a cent so
 * a tiny cost never reads as `$0.00`.
 */
export function formatMoney(value: Money, locale: string): string {
  const options: Intl.NumberFormatOptions = isFraction(value)
    ? { style: 'currency', currency: 'USD', maximumSignificantDigits: 2 }
    : { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2 };
  return new Intl.NumberFormat(locale, options).format(decimal(value));
}

/**
 * The cost of one request: below a dollar three significant digits ("$0.0101"), since most requests cost cents or
 * less; otherwise as `formatMoney`.
 */
export function formatRequestCost(value: Money, locale: string): string {
  if (Math.abs(toNumber(value)) >= 1) return formatMoney(value, locale);
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: 'USD',
    minimumSignificantDigits: 1,
    maximumSignificantDigits: 3,
  }).format(decimal(value));
}

/** A price per million tokens, exactly as set: up to 6 decimals ("$0.125", "$10.00"). */
export function formatPrice(value: Money, locale: string): string {
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  }).format(decimal(value));
}

/** Short money for chart axes ("$1.2K"); drawing needs numbers, so a float is fine here. */
export function formatMoneyShort(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: 'USD',
    notation: 'compact',
    maximumSignificantDigits: 3,
  }).format(value);
}

/** A number of the API for drawing and percentages only: what is shown as money stays the decimal string. */
export function toNumber(value: Money | number | null | undefined): number {
  if (typeof value === 'number') return value;
  if (value === null || value === undefined) return 0;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

/** "184.2M": tokens and requests at a glance. */
export function formatCompact(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(value);
}

/** Every token of the period: input (cached included) and output. */
export function totalTokens(totals: UsageTotals): number {
  return totals.input_tokens + totals.output_tokens;
}

/**
 * Change against the previous period in whole percent, or `null` when there is nothing to compare with (the
 * previous period was empty).
 */
export function percentChange(current: number, previous: number): number | null {
  if (previous === 0) return null;
  return Math.round(((current - previous) / previous) * 100);
}

export function isZero(value: Money): boolean {
  return !/[1-9]/.test(decimal(value));
}

const SCALE = 12; // the API's money has 12 decimal places (numeric(24,12))

function toScaled(value: Money): bigint {
  const text = decimal(value);
  const negative = text.startsWith('-');
  const [whole = '0', fraction = ''] = text.replace('-', '').split('.');
  const scaled = BigInt(whole + fraction.padEnd(SCALE, '0').slice(0, SCALE));
  return negative ? -scaled : scaled;
}

/** Exact sum of decimal strings (the "other" line of a chart), back as a decimal string. */
export function sumMoney(values: readonly Money[]): Money {
  const total = values.reduce((sum, value) => sum + toScaled(value), 0n);
  const negative = total < 0n;
  const digits = (negative ? -total : total).toString().padStart(SCALE + 1, '0');
  return `${negative ? '-' : ''}${digits.slice(0, -SCALE)}.${digits.slice(-SCALE)}`;
}

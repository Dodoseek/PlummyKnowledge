import type { UsagePeriod } from './usageApi';

/** Statistics are counted by UTC days (API_CONTRACTS §2.19); the page works in UTC dates too. */
export type PeriodPreset = 'today' | '7d' | '30d' | 'thisMonth' | 'lastMonth' | 'custom';

export const PERIOD_PRESETS: Exclude<PeriodPreset, 'custom'>[] = [
  'today',
  '7d',
  '30d',
  'thisMonth',
  'lastMonth',
];

/** The API accepts at most 400 days. */
export const MAX_PERIOD_DAYS = 400;

const DAY_MS = 86_400_000;

export function isoDate(date: Date): string {
  return date.toISOString().slice(0, 10);
}

export function parseDate(value: string): Date {
  return new Date(`${value}T00:00:00Z`);
}

export function addDays(value: string, days: number): string {
  return isoDate(new Date(parseDate(value).getTime() + days * DAY_MS));
}

function monthStart(value: string, shift = 0): string {
  const date = parseDate(value);
  return isoDate(new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + shift, 1)));
}

function monthEnd(value: string): string {
  return addDays(monthStart(value, 1), -1);
}

export function todayUtc(now: Date = new Date()): string {
  return isoDate(now);
}

export function presetPeriod(preset: Exclude<PeriodPreset, 'custom'>, today: string): UsagePeriod {
  switch (preset) {
    case 'today':
      return { from: today, to: today };
    case '7d':
      return { from: addDays(today, -6), to: today };
    case '30d':
      return { from: addDays(today, -29), to: today };
    case 'thisMonth':
      return { from: monthStart(today), to: today };
    case 'lastMonth': {
      const from = monthStart(today, -1);
      return { from, to: monthEnd(from) };
    }
  }
}

/** Days in the period, both ends included. */
export function periodDays({ from, to }: UsagePeriod): number {
  return Math.round((parseDate(to).getTime() - parseDate(from).getTime()) / DAY_MS) + 1;
}

/**
 * The period before or after this one: a whole calendar month moves by a month, any other period by its own
 * length. The future is cut at today.
 */
export function shiftPeriod(period: UsagePeriod, direction: -1 | 1, today: string): UsagePeriod {
  const wholeMonth =
    period.from === monthStart(period.from) &&
    (period.to === monthEnd(period.from) || (period.to === today && monthStart(today) === period.from));
  let next: UsagePeriod;
  if (wholeMonth) {
    const from = monthStart(period.from, direction);
    next = { from, to: monthEnd(from) };
  } else {
    const length = periodDays(period);
    next = { from: addDays(period.from, direction * length), to: addDays(period.to, direction * length) };
  }
  return next.to > today ? { from: next.from, to: today } : next;
}

/** A period the API accepts: dates in order, not in the future, at most 400 days. */
export function isValidPeriod(period: UsagePeriod, today: string): boolean {
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(period.from) &&
    /^\d{4}-\d{2}-\d{2}$/.test(period.to) &&
    period.from <= period.to &&
    period.to <= today &&
    periodDays(period) <= MAX_PERIOD_DAYS
  );
}

/** "1 Dec – 5 Dec" in the user's language. */
export function formatPeriod({ from, to }: UsagePeriod, locale: string): string {
  const format = new Intl.DateTimeFormat(locale, {
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
    ...(from.slice(0, 4) !== to.slice(0, 4) && { year: 'numeric' }),
  });
  return from === to ? format.format(parseDate(from)) : format.formatRange(parseDate(from), parseDate(to));
}

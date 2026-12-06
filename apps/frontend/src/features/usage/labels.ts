import type { Lookup, Translate } from '../../i18n/context';
import type { BreakdownGroup, BreakdownItem, UsageInterval } from './usageApi';

/** A bucket of a chart in the user's language; buckets are UTC, as the statistics are. */
export function bucketLabel(
  bucket: string,
  interval: Exclude<UsageInterval, 'auto'>,
  locale: string,
  short: boolean,
): string {
  const date = new Date(bucket);
  const options: Intl.DateTimeFormatOptions =
    interval === 'hour'
      ? short
        ? { hour: '2-digit', minute: '2-digit' }
        : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }
      : interval === 'month'
        ? { month: short ? 'short' : 'long', year: 'numeric' }
        : short
          ? { day: 'numeric', month: 'short' }
          : { day: 'numeric', month: 'long', year: 'numeric' };
  return new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' }).format(date);
}

/** An operation code in words; an unknown one (a newer backend) is shown as is. */
export function operationName(code: string, lookup: Lookup): string {
  return lookup(`usageOperation.${code}`) ?? code;
}

/**
 * The name of a group: the backend names users, assistants, knowledge bases and providers; a model is its id, an
 * operation is translated; `null` means the object was deleted since.
 */
export function groupName(
  group: BreakdownGroup,
  key: string | null,
  label: string | null,
  t: Translate,
  lookup: Lookup,
): string {
  if (group === 'operation' && key !== null) return operationName(key, lookup);
  if (group === 'status' && key !== null) return lookup(`usageStatus.${key}`) ?? key;
  if (group === 'error_code' && key !== null) return lookup(`usageError.${key}`) ?? key;
  if (label !== null) return label;
  if (group === 'model' && key !== null) return key;
  return t(`usage.deleted.${group}`);
}

export function itemName(group: BreakdownGroup, item: BreakdownItem, t: Translate, lookup: Lookup): string {
  return item.other ? t('usage.other') : groupName(group, item.key, item.label, t, lookup);
}

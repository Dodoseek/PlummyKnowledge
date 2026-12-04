import type { I18n, Lookup, Translate } from '../../i18n/context';

/** Why a document was not indexed, by the pipeline's stable error code (`ingestionError.<code>`). */
export function ingestionErrorMessage(code: string, lookup: Lookup): string {
  return lookup(`ingestionError.${code}`) ?? lookup('ingestionError.unknown', { code }) ?? code;
}

const UNITS = ['size.kb', 'size.mb', 'size.gb'] as const;

export function formatBytes(bytes: number, { t, formatNumber }: Pick<I18n, 't' | 'formatNumber'>): string {
  if (bytes < 1024) return t('size.b', { value: formatNumber(bytes) });
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = value < 10 ? 1 : 0;
  return t(UNITS[unit] ?? 'size.gb', {
    value: formatNumber(value, { minimumFractionDigits: digits, maximumFractionDigits: digits }),
  });
}

/** Where a search hit sits in its document: section, pages, sheet and rows (null parts are left out). */
export function hitLocation(
  hit: {
    section_path: string[];
    page_start: number | null;
    page_end: number | null;
    sheet_name: string | null;
    row_start: number | null;
    row_end: number | null;
  },
  t: Translate,
): string {
  const range = (start: number, end: number | null) =>
    end === null || end === start ? String(start) : `${String(start)}–${String(end)}`;
  const parts: string[] = [];
  if (hit.section_path.length > 0) parts.push(hit.section_path.join(' › '));
  if (hit.page_start !== null) parts.push(t('place.page', { page: range(hit.page_start, hit.page_end) }));
  if (hit.sheet_name !== null) parts.push(t('place.sheet', { sheet: hit.sheet_name }));
  if (hit.row_start !== null) parts.push(t('place.rows', { rows: range(hit.row_start, hit.row_end) }));
  return parts.join(' · ');
}

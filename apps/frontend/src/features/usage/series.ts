import type { Translate } from '../../i18n/context';
import type { ChartSeries } from './charts/TimeChart';
import { formatMoney, sumMoney, toNumber } from './format';
import type { CostSource, UsageSeries, UsageTimeseries } from './usageApi';

const COLORS = ['chart.1', 'chart.2', 'chart.3', 'chart.4', 'chart.5'];
const money = (value: unknown) => (typeof value === 'string' ? value : '0');

function seriesTotal(series: UsageSeries): number {
  return series.points.reduce((sum, point) => sum + toNumber(money(point.values.cost_total)), 0);
}

/** The worst source of a bucket across series: billed only when every part is billed. */
function combine(sources: CostSource[]): CostSource {
  if (sources.every((source) => source === 'billed')) return 'billed';
  if (sources.every((source) => source === 'estimate')) return 'estimate';
  return 'mixed';
}

/**
 * Lines of the chart: up to five groups by spend in their own colors, the rest summed exactly into "other" (a
 * sixth color would not stay distinguishable).
 */
export function chartSeries(
  data: UsageTimeseries,
  name: (series: UsageSeries) => string,
  t: Translate,
  locale: string,
): ChartSeries[] {
  const ranked = [...data.series].sort((a, b) => seriesTotal(b) - seriesTotal(a));
  const shown = ranked.slice(0, COLORS.length);
  const rest = ranked.slice(COLORS.length);
  const detail = (source: CostSource) => t(`usage.source.${source}`);
  const lines: ChartSeries[] = shown.map((series, index) => ({
    key: series.group ?? 'all',
    name: name(series),
    color: COLORS[index] ?? 'chart.other',
    points: series.points.map((point) => {
      const value = money(point.values.cost_total);
      return { value: toNumber(value), display: formatMoney(value, locale), source: point.source };
    }),
    details: series.points.map((point) => detail(point.source)),
  }));
  if (rest.length > 0) {
    const buckets = rest[0]?.points.length ?? 0;
    const points = Array.from({ length: buckets }, (_, index) => {
      const parts = rest.map((series) => series.points[index]).filter((point) => point !== undefined);
      const value = sumMoney(parts.map((point) => money(point.values.cost_total)));
      return {
        value: toNumber(value),
        display: formatMoney(value, locale),
        source: combine(parts.map((point) => point.source)),
      };
    });
    lines.push({
      key: 'other',
      name: t('usage.otherCount', { count: rest.length }),
      color: 'chart.other',
      points,
      details: points.map((point) => detail(point.source)),
    });
  }
  return lines;
}

import { Box, Flex, HStack, Stack, Text, VisuallyHidden } from '@chakra-ui/react';
import { useState, type KeyboardEvent, type MouseEvent } from 'react';

import type { CostSource } from '../usageApi';

/** Width of the drawing in its own units; the SVG stretches horizontally, one unit tall is one pixel. */
const WIDTH = 1000;
const HEIGHT = 220;
const TICKS = 4;

export interface ChartPoint {
  value: number;
  /** The exact value for the tooltip and the table (money stays the API's decimal string). */
  display: string;
  source?: CostSource;
}

export interface ChartSeries {
  key: string;
  name: string;
  /** A color token of the theme (`chart.1` … `chart.5`, `chart.other`). */
  color: string;
  points: ChartPoint[];
  /** A breakdown of the tooltip line, like "Billed $41.20 · Estimate $43.05". */
  details?: (string | null)[];
}

export type ChartMode = 'line' | 'bars';

function cssColor(token: string): string {
  return `var(--chakra-colors-${token.replace('.', '-')})`;
}

/** 1, 2, 2.5, 5 × 10ⁿ at or above the value, so grid lines fall on round numbers. */
function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find((candidate) => candidate * power >= value) ?? 10;
  return step * power;
}

/** About six labels under the axis, whatever the number of buckets. */
function labelIndexes(count: number): number[] {
  if (count <= 7) return Array.from({ length: count }, (_, index) => index);
  const step = Math.ceil(count / 6);
  const indexes: number[] = [];
  for (let index = 0; index < count; index += step) indexes.push(index);
  return indexes;
}

/** Estimated (or partly estimated) values are drawn dashed or lighter: the provider has not billed them yet. */
const estimated = (point: ChartPoint | undefined) => point?.source !== undefined && point.source !== 'billed';

function linePaths(series: ChartSeries, max: number, count: number) {
  const x = (index: number) => ((index + 0.5) / count) * WIDTH;
  const y = (value: number) => HEIGHT - (value / max) * HEIGHT;
  const solid: string[] = [];
  const dashed: string[] = [];
  series.points.forEach((point, index) => {
    const next = series.points[index + 1];
    if (next === undefined) return;
    const segment = `M${x(index)},${y(point.value)}L${x(index + 1)},${y(next.value)}`;
    (estimated(point) || estimated(next) ? dashed : solid).push(segment);
  });
  // A single bucket has no segment: a short level line still shows the value.
  if (series.points.length === 1 && series.points[0] !== undefined) {
    const point = series.points[0];
    const segment = `M${WIDTH * 0.25},${y(point.value)}L${WIDTH * 0.75},${y(point.value)}`;
    (estimated(point) ? dashed : solid).push(segment);
  }
  return { solid: solid.join(''), dashed: dashed.join('') };
}

/**
 * Values over time as lines or stacked bars, with a crosshair and a tooltip (mouse and arrow keys) and the same
 * numbers in a table for screen readers. One y-axis only.
 */
export function TimeChart({
  buckets,
  bucketLabel,
  series,
  mode,
  formatAxis,
  ariaLabel,
  tableCaption,
}: {
  /** Start of every bucket, in order; every series has one point per bucket. */
  buckets: string[];
  bucketLabel: (bucket: string, short: boolean) => string;
  series: ChartSeries[];
  mode: ChartMode;
  formatAxis: (value: number) => string;
  ariaLabel: string;
  tableCaption: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const count = buckets.length;
  const stackTotals = buckets.map((_, index) =>
    series.reduce((sum, item) => sum + Math.max(item.points[index]?.value ?? 0, 0), 0),
  );
  const peak =
    mode === 'bars'
      ? Math.max(0, ...stackTotals)
      : Math.max(0, ...series.flatMap((item) => item.points.map((point) => point.value)));
  const max = niceMax(peak);
  const ticks = Array.from({ length: TICKS + 1 }, (_, index) => (max / TICKS) * index);

  const pick = (event: MouseEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    if (box.width === 0 || count === 0) return;
    const index = Math.floor(((event.clientX - box.left) / box.width) * count);
    setActive(Math.min(Math.max(index, 0), count - 1));
  };
  const step = (event: KeyboardEvent<HTMLDivElement>) => {
    if (count === 0) return;
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault();
      const delta = event.key === 'ArrowRight' ? 1 : -1;
      setActive((current) => Math.min(Math.max((current ?? (delta > 0 ? -1 : count)) + delta, 0), count - 1));
    } else if (event.key === 'Escape') {
      setActive(null);
    }
  };

  const slot = WIDTH / Math.max(count, 1);
  const barWidth = slot * (count > 40 ? 0.8 : 0.6);

  // The time axis reads left to right in every language, Arabic included.
  return (
    <Stack spacing={3} dir="ltr">
      <Flex gap={2} minW={0}>
        {/* Y-axis labels: text in the page, not in the stretched drawing. */}
        <Box position="relative" h={`${HEIGHT}px`} w="14" flexShrink={0} aria-hidden="true">
          {ticks.map((tick) => (
            <Text
              key={tick}
              position="absolute"
              right={0}
              top={`${HEIGHT - (tick / max) * HEIGHT}px`}
              transform="translateY(-50%)"
              fontSize="xs"
              color="fg.subtle"
              whiteSpace="nowrap"
            >
              {formatAxis(tick)}
            </Text>
          ))}
        </Box>
        <Box flex="1" minW={0}>
          <Box
            position="relative"
            h={`${HEIGHT}px`}
            role="img"
            aria-label={ariaLabel}
            tabIndex={0}
            outline="none"
            borderRadius="sm"
            _focusVisible={{ boxShadow: 'outline' }}
            onMouseMove={pick}
            onMouseLeave={() => {
              setActive(null);
            }}
            onKeyDown={step}
            onBlur={() => {
              setActive(null);
            }}
            data-testid="time-chart"
          >
            <svg
              width="100%"
              height={HEIGHT}
              viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
              preserveAspectRatio="none"
              aria-hidden="true"
              style={{ display: 'block', overflow: 'visible' }}
            >
              {ticks.map((tick) => (
                <line
                  key={tick}
                  x1={0}
                  x2={WIDTH}
                  y1={HEIGHT - (tick / max) * HEIGHT}
                  y2={HEIGHT - (tick / max) * HEIGHT}
                  stroke={cssColor('chart.grid')}
                  strokeWidth={1}
                  vectorEffect="non-scaling-stroke"
                />
              ))}
              {mode === 'bars'
                ? buckets.map((bucket, index) => {
                    let base = HEIGHT;
                    return (
                      <g key={bucket}>
                        {series.map((item) => {
                          const point = item.points[index];
                          const height = ((point?.value ?? 0) / max) * HEIGHT;
                          if (point === undefined || height <= 0) return null;
                          // A 2px gap of the surface between stacked segments.
                          const top = base - height;
                          const drawn = Math.max(height - (base < HEIGHT ? 2 : 0), 0.5);
                          base = top;
                          return (
                            <rect
                              key={item.key}
                              x={index * slot + (slot - barWidth) / 2}
                              y={top}
                              width={barWidth}
                              height={drawn}
                              fill={cssColor(item.color)}
                              fillOpacity={estimated(point) ? 0.45 : 1}
                              stroke={estimated(point) ? cssColor(item.color) : 'none'}
                              strokeDasharray={estimated(point) ? '4 3' : undefined}
                              strokeWidth={1}
                              vectorEffect="non-scaling-stroke"
                            />
                          );
                        })}
                      </g>
                    );
                  })
                : series.map((item) => {
                    const paths = linePaths(item, max, count);
                    return (
                      <g key={item.key}>
                        {paths.solid !== '' && (
                          <path
                            d={paths.solid}
                            fill="none"
                            stroke={cssColor(item.color)}
                            strokeWidth={2}
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            vectorEffect="non-scaling-stroke"
                          />
                        )}
                        {paths.dashed !== '' && (
                          <path
                            d={paths.dashed}
                            fill="none"
                            stroke={cssColor(item.color)}
                            strokeWidth={2}
                            strokeDasharray="6 5"
                            strokeLinecap="round"
                            vectorEffect="non-scaling-stroke"
                          />
                        )}
                      </g>
                    );
                  })}
            </svg>
            {active !== null && (
              <>
                <Box
                  position="absolute"
                  top={0}
                  bottom={0}
                  left={`${((active + 0.5) / count) * 100}%`}
                  borderLeftWidth="1px"
                  borderColor="border.strong"
                  pointerEvents="none"
                />
                {mode === 'line' &&
                  series.map((item) => {
                    const point = item.points[active];
                    if (point === undefined) return null;
                    return (
                      <Box
                        key={item.key}
                        position="absolute"
                        left={`${((active + 0.5) / count) * 100}%`}
                        top={`${HEIGHT - (point.value / max) * HEIGHT}px`}
                        boxSize="10px"
                        transform="translate(-50%, -50%)"
                        borderRadius="full"
                        bg={item.color}
                        borderWidth="2px"
                        borderColor="bg.surface"
                        pointerEvents="none"
                      />
                    );
                  })}
                <ChartTooltip
                  left={(active + 0.5) / count}
                  title={bucketLabel(buckets[active] ?? '', false)}
                  rows={series.map((item) => ({
                    key: item.key,
                    name: item.name,
                    color: item.color,
                    value: item.points[active]?.display ?? '—',
                    detail: item.details?.[active] ?? null,
                  }))}
                />
              </>
            )}
          </Box>
          <Box position="relative" h="5" mt={1} aria-hidden="true">
            {labelIndexes(count).map((index) => (
              <Text
                key={buckets[index]}
                position="absolute"
                left={`${((index + 0.5) / count) * 100}%`}
                transform="translateX(-50%)"
                fontSize="xs"
                color="fg.subtle"
                whiteSpace="nowrap"
              >
                {bucketLabel(buckets[index] ?? '', true)}
              </Text>
            ))}
          </Box>
        </Box>
      </Flex>
      <VisuallyHidden>
        <table>
          <caption>{tableCaption}</caption>
          <thead>
            <tr>
              <th scope="col">—</th>
              {series.map((item) => (
                <th key={item.key} scope="col">
                  {item.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {buckets.map((bucket, index) => (
              <tr key={bucket}>
                <th scope="row">{bucketLabel(bucket, false)}</th>
                {series.map((item) => (
                  <td key={item.key}>{item.points[index]?.display ?? '—'}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </VisuallyHidden>
    </Stack>
  );
}

function ChartTooltip({
  left,
  title,
  rows,
}: {
  /** Share of the width, 0–1. */
  left: number;
  title: string;
  rows: { key: string; name: string; color: string; value: string; detail: string | null }[];
}) {
  // Kept inside the chart: anchored left of the crosshair on the right half.
  const flip = left > 0.5;
  return (
    <Box
      position="absolute"
      top={2}
      left={`${left * 100}%`}
      transform={flip ? 'translateX(calc(-100% - 12px))' : 'translateX(12px)'}
      bg="bg.raised"
      borderWidth="1px"
      borderColor="border.subtle"
      borderRadius="lg"
      boxShadow="md"
      px={3}
      py={2}
      minW="44"
      maxW="72"
      pointerEvents="none"
      zIndex={1}
      data-testid="chart-tooltip"
    >
      <Text fontSize="xs" color="fg.muted" mb={1}>
        {title}
      </Text>
      <Stack spacing={1}>
        {rows.map((row) => (
          <Stack key={row.key} spacing={0}>
            <HStack spacing={2} justify="space-between">
              <HStack spacing={2} minW={0}>
                <Box boxSize="8px" borderRadius="full" bg={row.color} flexShrink={0} />
                <Text fontSize="sm" noOfLines={1}>
                  {row.name}
                </Text>
              </HStack>
              <Text fontSize="sm" fontWeight="bold" whiteSpace="nowrap">
                {row.value}
              </Text>
            </HStack>
            {row.detail !== null && (
              <Text fontSize="xs" color="fg.subtle" pl={4}>
                {row.detail}
              </Text>
            )}
          </Stack>
        ))}
      </Stack>
    </Box>
  );
}

/** Series names next to their colors; identity is never color alone. */
export function ChartLegend({ series }: { series: { key: string; name: string; color: string }[] }) {
  return (
    <Flex wrap="wrap" columnGap={4} rowGap={1} data-testid="chart-legend">
      {series.map((item) => (
        <HStack key={item.key} spacing={2} minW={0}>
          <Box w="12px" h="3px" borderRadius="full" bg={item.color} flexShrink={0} />
          <Text fontSize="sm" color="fg.muted" noOfLines={1}>
            {item.name}
          </Text>
        </HStack>
      ))}
    </Flex>
  );
}

/** How billed and estimated parts are drawn. */
export function SourceLegend({
  billed,
  estimate,
  mode,
}: {
  billed: string;
  estimate: string;
  mode: ChartMode;
}) {
  return (
    <HStack spacing={4} flexWrap="wrap" fontSize="sm" color="fg.muted">
      <HStack spacing={2}>
        <svg width="20" height="8" aria-hidden="true">
          {mode === 'line' ? (
            <line x1="0" x2="20" y1="4" y2="4" stroke="currentColor" strokeWidth="2" />
          ) : (
            <rect x="4" y="0" width="12" height="8" fill="currentColor" />
          )}
        </svg>
        <Text>{billed}</Text>
      </HStack>
      <HStack spacing={2}>
        <svg width="20" height="8" aria-hidden="true">
          {mode === 'line' ? (
            <line x1="0" x2="20" y1="4" y2="4" stroke="currentColor" strokeWidth="2" strokeDasharray="5 4" />
          ) : (
            <rect
              x="4.5"
              y="0.5"
              width="11"
              height="7"
              fill="currentColor"
              fillOpacity="0.45"
              stroke="currentColor"
              strokeDasharray="3 2"
            />
          )}
        </svg>
        <Text>{estimate}</Text>
      </HStack>
    </HStack>
  );
}

/** A small trend line in a table row: the shape only, the numbers are in the next cells. */
export function Sparkline({ values, label }: { values: number[]; label: string }) {
  if (values.length < 2) {
    return (
      <Text color="fg.subtle" aria-label={label}>
        —
      </Text>
    );
  }
  const max = Math.max(...values, 0);
  const points = values
    .map(
      (value, index) => `${(index / (values.length - 1)) * 100},${max === 0 ? 26 : 26 - (value / max) * 24}`,
    )
    .join(' ');
  return (
    <svg width="96" height="28" viewBox="0 0 100 28" preserveAspectRatio="none" role="img" aria-label={label}>
      <polyline
        points={points}
        fill="none"
        stroke={cssColor('chart.1')}
        strokeWidth={1.5}
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

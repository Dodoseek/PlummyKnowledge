import type { PeriodPreset } from './period';
import type { UsageFilters, UsagePeriod } from './usageApi';

export interface PeriodState {
  preset: PeriodPreset;
  period: UsagePeriod;
}

/** One value per filter: the page filters by one provider, model, assistant, person or operation at a time. */
export interface FilterState {
  provider: string;
  model: string;
  assistant: string;
  user: string;
  operation: string;
}

export const NO_FILTERS: FilterState = { provider: '', model: '', assistant: '', user: '', operation: '' };

export function filtersToParams(filters: FilterState): UsageFilters {
  return {
    ...(filters.provider !== '' && { provider_id: [filters.provider] }),
    ...(filters.model !== '' && { model_id: [filters.model] }),
    ...(filters.assistant !== '' && { assistant_id: [filters.assistant] }),
    ...(filters.user !== '' && { user_id: [filters.user] }),
    ...(filters.operation !== '' && {
      operation: [filters.operation as NonNullable<UsageFilters['operation']>[number]],
    }),
  };
}

export function activeFilters(filters: FilterState): number {
  return Object.values(filters).filter((value) => value !== '').length;
}

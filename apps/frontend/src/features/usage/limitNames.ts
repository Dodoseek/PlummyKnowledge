import { useI18n } from '../../i18n/context';
import { useGetUsageBreakdownQuery, type LimitScope, type UsageLimit, type UsagePeriod } from './usageApi';

/**
 * Names of the objects limits are set on, as the statistics name them (the page needs only `usage.read`). An
 * object without spend in the period is not named there: it is shown by its kind.
 */
export function useLimitNames(period: UsagePeriod): (limit: UsageLimit) => string {
  const { t } = useI18n();
  const providers = useGetUsageBreakdownQuery({ ...period, group_by: 'provider', limit: 50 });
  const assistants = useGetUsageBreakdownQuery({ ...period, group_by: 'assistant', limit: 50 });
  const users = useGetUsageBreakdownQuery({ ...period, group_by: 'user', limit: 50 });
  const sources: Record<Exclude<LimitScope, 'instance'>, typeof providers> = {
    provider: providers,
    assistant: assistants,
    user: users,
  };
  return (limit) => {
    if (limit.scope === 'instance' || limit.scope_id === null) return t('usage.limit.instance');
    const item = sources[limit.scope].data?.items.find((candidate) => candidate.key === limit.scope_id);
    return item?.label ?? t(`usage.limit.unnamed.${limit.scope}`);
  };
}

/** A provider's name as the statistics give it, or its kind when it has no spend in the period. */
export function useProviderName(period: UsagePeriod): (id: string) => string {
  const { t } = useI18n();
  const providers = useGetUsageBreakdownQuery({ ...period, group_by: 'provider', limit: 50 });
  return (id) =>
    providers.data?.items.find((item) => item.key === id)?.label ?? t('usage.limit.unnamed.provider');
}

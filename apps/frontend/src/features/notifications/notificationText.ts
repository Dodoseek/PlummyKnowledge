import type { Lookup, Translate } from '../../i18n/context';
import { formatMoney } from '../usage/format';
import type { AppNotification } from './notificationsApi';

export interface NotificationText {
  title: string;
  text: string;
  /** Where to see more, only when the reader can open it (the page checks again). */
  link?: { to: string; label: string };
}

interface Reader {
  userId: string | undefined;
  canReadUsage: boolean;
  canManageProviders: boolean;
}

/**
 * A notification in words. It carries ids, not names (names change and may be hidden from the reader), so the
 * scope is said by its kind; the Limits tab names it for those who can open it.
 */
export function notificationText(
  notification: AppNotification,
  reader: Reader,
  { t, lookup, locale }: { t: Translate; lookup: Lookup; locale: string },
): NotificationText {
  const params = notification.params;
  if (notification.kind === 'usage_limit_threshold' || notification.kind === 'usage_limit_reached') {
    const own = params.scope === 'user' && params.scope_id === reader.userId;
    const scope = own
      ? t('notifications.scope.own')
      : (lookup(`notifications.scope.${params.scope ?? ''}`) ?? t('notifications.scope.unknown'));
    const amounts = {
      scope,
      spent: formatMoney(params.spent ?? '0', locale),
      amount: formatMoney(params.amount ?? '0', locale),
    };
    const link = reader.canReadUsage
      ? { to: '/admin/usage?tab=limits', label: t('notifications.openLimits') }
      : undefined;
    const reached = notification.kind === 'usage_limit_reached';
    return {
      title: reached
        ? params.hard === true
          ? t('notifications.reached.hardTitle')
          : t('notifications.reached.title')
        : t('notifications.threshold.title', { threshold: params.threshold ?? 0 }),
      text: reached
        ? params.hard === true
          ? t('notifications.reached.hardText', amounts)
          : t('notifications.reached.text', amounts)
        : t('notifications.threshold.text', amounts),
      ...(link !== undefined && { link }),
    };
  }
  if (notification.kind === 'billing_sync_failed') {
    const error =
      params.error_code == null ? '' : (lookup(`billingError.${params.error_code}`) ?? params.error_code);
    return {
      title: t('notifications.billing.title'),
      text: t('notifications.billing.text', { failures: params.failures ?? 0, error }),
      ...(reader.canManageProviders &&
        params.provider_id !== undefined && {
          link: { to: `/admin/providers/${params.provider_id}`, label: t('notifications.billing.open') },
        }),
    };
  }
  return { title: t('notifications.unknown.title'), text: t('notifications.unknown.text') };
}

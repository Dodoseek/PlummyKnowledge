import type { MessageKey } from '../../i18n/catalogs';
import type { I18n, Lookup, Translate } from '../../i18n/context';
import type { ApiError } from '../../shared/api/errors';
import { fieldErrorMessage, messageFor } from '../../shared/api/messages';
import type { SourceType } from './sourcesApi';

export type ExternalType = Exclude<SourceType, 'upload'>;

export const EXTERNAL_TYPES: readonly ExternalType[] = ['google_drive', 'microsoft_365', 'yandex_disk'];

/** What the UI calls each provider (ADR-020, ADR-021, ADR-040). Display only. */
export interface Provider {
  type: ExternalType;
  /** The service, e.g. in "not reachable". A product name (localized where the product is: Яндекс Диск). */
  service: string;
  /** Who grants and revokes the access. */
  company: string;
  account: string;
  /** The top level of the folder picker. */
  root: string;
  /** What the warning about the breadth of the access says the account can read. */
  reach: string;
}

export function providerOf(type: SourceType, t: Translate): Provider {
  const kind: ExternalType = type === 'upload' ? 'google_drive' : type;
  return {
    type: kind,
    service: t(`provider.${kind}.service`),
    company: t(`provider.${kind}.company`),
    account: t(`provider.${kind}.account`),
    root: t(`provider.${kind}.root`),
    reach: t(`provider.${kind}.reach`),
  };
}

function params(provider: Provider) {
  return {
    service: provider.service,
    company: provider.company,
    account: provider.account,
    root: provider.root,
    reach: provider.reach,
  };
}

/** A message that differs by provider (`<key>.<type>`), else the common one (`<key>`). */
function providerMessage(key: string, provider: Provider, lookup: Lookup): string | undefined {
  return lookup(`${key}.${provider.type}`, params(provider)) ?? lookup(key, params(provider));
}

/** Connector and source error codes (API_CONTRACTS.md §2.9); also the codes of a failed sync. */
export function sourceErrorMessage(code: string, provider: Provider, lookup: Lookup): string {
  return (
    providerMessage(`sourceError.${code}`, provider, lookup) ??
    lookup('sourceError.unknown', { code }) ??
    code
  );
}

export function sourceApiMessage(error: ApiError, provider: Provider, lookup: Lookup): string {
  // A field error (a bad folder) carries the precise reason; then codes of this feature, then the shared map.
  const field = error.fieldErrors?.[0];
  if (field !== undefined) return fieldErrorMessage(field, lookup);
  const message =
    error.code !== undefined ? providerMessage(`sourceError.${error.code}`, provider, lookup) : undefined;
  return message ?? messageFor(error, lookup);
}

/** Why connecting an account failed: the `reason` the OAuth callback puts into the redirect. */
export function oauthFailureMessage(
  reason: string | null,
  provider: Provider | undefined,
  { t, lookup }: Pick<I18n, 't' | 'lookup'>,
): string {
  const known = reason?.startsWith('oauth_') === true && lookup(`oauthError.${reason}`) !== undefined;
  if (!known) {
    return provider !== undefined
      ? t('oauthError.failed', { account: provider.account })
      : t('oauthError.failedAny');
  }
  if (provider === undefined && (reason === 'oauth_no_refresh_token' || reason === 'oauth_scope_missing')) {
    return t('oauthError.accessNotGranted');
  }
  // For a redirect that names no known source (an invalid `state` names none).
  const shown: Provider = provider ?? {
    type: 'google_drive',
    service: t('provider.any.service'),
    company: t('provider.any.company'),
    account: t('provider.any.account'),
    root: '',
    reach: '',
  };
  const text = providerMessage(`oauthError.${reason}`, shown, lookup) ?? '';
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export const INTERVALS: { value: string; label: MessageKey }[] = [
  { value: '', label: 'interval.manual' },
  { value: '5', label: 'interval.5' },
  { value: '15', label: 'interval.15' },
  { value: '60', label: 'interval.60' },
  { value: '360', label: 'interval.360' },
  { value: '1440', label: 'interval.1440' },
];

export function intervalLabel(minutes: number | null, t: Translate): string {
  if (minutes === null) return t('interval.manual');
  const known = INTERVALS.find((item) => item.value === String(minutes));
  return known !== undefined ? t(known.label) : t('interval.minutes', { count: minutes });
}

/** Only a web address may leave the app: the authorization URL comes from the backend, the check is extra. */
export function isWebUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:';
  } catch {
    return false;
  }
}

export function formatTime(value: string | null, formatDateTime: I18n['formatDateTime']): string {
  return value === null ? '—' : formatDateTime(value);
}

/** Leaving the app for the provider's consent page; an object so tests can replace it. */
export const browser = {
  assign(url: string) {
    window.location.assign(url);
  },
  /** The consent page in a new tab, without a reference back to this one (ADR-040 §1a). */
  open(url: string) {
    window.open(url, '_blank', 'noopener,noreferrer');
  },
};

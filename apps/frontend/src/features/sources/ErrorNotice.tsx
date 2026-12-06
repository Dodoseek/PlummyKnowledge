import type { SerializedError } from '@reduxjs/toolkit';
import type { FetchBaseQueryError } from '@reduxjs/toolkit/query';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { sourceApiMessage, type Provider } from './format';

export type RequestError = FetchBaseQueryError | SerializedError | undefined;

/** A failed request about a source, in the words of its provider. */
export function ErrorNotice({
  error,
  provider,
  title,
}: {
  error: RequestError;
  provider: Provider;
  title?: string;
}) {
  const { t, lookup } = useI18n();
  if (error === undefined) return null;
  const apiError = toApiError(error);
  return (
    <ApiErrorAlert
      error={apiError}
      message={sourceApiMessage(apiError, provider, lookup)}
      title={title ?? t('common.notDone')}
    />
  );
}

import type { ApiError } from '../api/errors';
import { ApiErrorAlert } from './ApiErrorAlert';

interface ErrorWithRetryProps {
  error: ApiError;
  title: string;
  onRetry: () => void;
}

export function ErrorWithRetry({ error, title, onRetry }: ErrorWithRetryProps) {
  return <ApiErrorAlert error={error} title={title} onRetry={onRetry} />;
}

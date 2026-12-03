import type { ApiError } from './errors';

/**
 * User-facing messages by backend error `code` (API_CONTRACTS.md §1.5). The UI branches on `code`, never on
 * `detail`; unknown codes fall back to the backend's safe `detail`/`title`.
 */
const MESSAGES: Record<string, string> = {
  invalid_credentials: 'Invalid email or password.',
  rate_limited: 'Too many attempts. Wait a minute and try again.',
  csrf_failed: 'The request was blocked by the security check. Reload the page and try again.',
  service_unavailable: 'The service is temporarily unavailable. Try again later.',
  setup_token_invalid:
    'The setup token is wrong, expired or already used. Ask the server operator for a new one ' +
    '(python -m plummy.cli setup init-token --rotate).',
  setup_already_completed: 'Setup has already been completed. Sign in instead.',
  unauthenticated: 'Your session has ended. Sign in again.',
  session_revoked: 'Your session was ended. Sign in again.',
  permission_denied: 'You do not have permission to do this.',
  not_found: 'It no longer exists or was never there.',
  email_taken: 'A user with this email already exists.',
  group_name_taken: 'A group with this name already exists.',
  last_administrator: 'The instance must keep at least one active administrator.',
  cannot_modify_self: 'You cannot disable or delete your own account.',
  invalid_user_state: 'This action is not possible in the user’s current state.',
  provider_name_taken: 'A provider with this name already exists.',
  provider_in_use: 'The provider is used by an embedding profile or an assistant and cannot be deleted.',
  model_id_taken: 'This provider already has a model with this ID.',
  embedding_profile_name_taken: 'An embedding profile with this name already exists.',
  reindex_required:
    'The model and vector settings of a profile cannot change. Create a new profile and reindex instead.',
  invalid_state: 'This change is not possible in the current state.',
  endpoint_not_allowed:
    'The server’s network policy does not allow this address. Ask the server operator to add it to the ' +
    'allowlist in the instance configuration.',
  secrets_not_configured:
    'Secret storage is not configured on the server (SECRETS_KEYRING_FILE). Keys cannot be saved yet.',
  secret_unavailable: 'The stored key cannot be decrypted on this server. Enter the key again.',
  assistant_name_taken: 'An assistant with this name already exists.',
  model_in_use: 'The model is used by an assistant and cannot be deleted. Change the assistant first.',
  knowledge_base_name_taken: 'A knowledge base with this name already exists.',
  unknown_embedding_profile: 'The embedding profile does not exist.',
  embedding_profile_not_active: 'The embedding profile is not active. Choose an active one.',
  dimensions_not_indexable: 'Vectors of this profile are too large to index. Choose a smaller profile.',
  provider_unavailable: 'The AI provider is disabled, deleted or unreachable.',
  payload_too_large: 'The file is larger than the server allows.',
  unsupported_media_type: 'This file type is not supported. Use PDF, DOCX, XLSX, TXT, CSV or Markdown.',
  empty_file: 'The file is empty.',
  source_unavailable: 'Uploads to this knowledge base are not possible right now.',
  no_version: 'The document has no version to index.',
  job_not_retryable: 'This job cannot be retried in its current state.',
  embedding_unavailable:
    'Search by meaning is not available: the embedding profile is retired or its AI provider is disabled. ' +
    'Keyword search still works.',
  provider_error: 'The AI provider request failed. Try again later.',
  provider_timeout: 'The AI provider did not answer in time. Try again.',
  egress_denied: 'The server’s network policy blocked the request to the AI provider.',
  assistant_unavailable:
    'The assistant is not available to you: it was disabled or you lost access to one of its knowledge bases.',
  message_already_sent: 'This message was already sent.',
  model_unavailable:
    'The assistant’s model is disabled or deleted. Ask an administrator to fix the assistant.',
  internal_error: 'Something went wrong on the server. Try again later.',
  activation_token_invalid:
    'This activation link is invalid, expired or already used. Ask your administrator for a new one.',
  password_reset_token_invalid:
    'This password reset link is invalid, expired or already used. Ask for a new one.',
  password_login_disabled:
    'Password sign-in is turned off on this instance. Sign in through your organization’s identity provider.',
  password_not_set:
    'Your account has no password: you sign in through your organization’s identity provider.',
};

/**
 * Messages for `/login?error=<code>`: the identity provider callback (ADR-026) redirects here on refusal.
 * Unknown codes are not shown verbatim — the parameter comes from the address bar.
 */
const SIGN_IN_MESSAGES: Record<string, string> = {
  oidc_failed: 'Sign-in through the identity provider failed. Try again.',
  oidc_denied: 'Sign-in was cancelled at the identity provider.',
  oidc_not_linked: 'There is no account for you on this instance yet. Ask your administrator to invite you.',
  oidc_email_unverified:
    'The identity provider has not confirmed your email address. Confirm it there and try again.',
  oidc_user_disabled: 'Your account is disabled. Contact your administrator.',
};

export function signInErrorMessage(code: string | null): string | undefined {
  if (code === null || code === '') return undefined;
  return SIGN_IN_MESSAGES[code] ?? SIGN_IN_MESSAGES.oidc_failed;
}

export function messageFor(error: ApiError): string {
  if (error.code !== undefined && error.code in MESSAGES) {
    return MESSAGES[error.code] ?? error.message;
  }
  return error.message;
}

/** Field errors keyed by the last path segment (`body.admin.password` → `password`). */
export function fieldErrorsByName(error: ApiError | undefined): Record<string, string> {
  const result: Record<string, string> = {};
  for (const item of error?.fieldErrors ?? []) {
    const name = item.field.split('.').at(-1);
    if (name !== undefined && !(name in result)) {
      result[name] = item.message;
    }
  }
  return result;
}

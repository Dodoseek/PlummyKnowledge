import { baseApi } from '../../shared/api/baseApi';
import type { Page } from '../admin/adminApi';

/** DTO of API_CONTRACTS.md §2.16. Events never hold secrets, tokens, passwords or document content. */
export type AuditOutcome = 'success' | 'denied' | 'failure';

/** The acting user as the account is now; `null` for a deleted account or an event without a user. */
export interface AuditActor {
  id: string;
  display_name: string;
  email: string;
}

export interface AuditEvent {
  id: string;
  created_at: string;
  actor_type: string;
  actor_user_id: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  outcome: AuditOutcome;
  correlation_id: string | null;
  ip_address: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
  actor: AuditActor | null;
  /** The target's current name; `null` when deleted or not named for this reader. */
  target_label: string | null;
}

/** Every action the backend records (`AuditAction`): the filter offers them with readable names. */
export const AUDIT_ACTIONS = [
  'auth.login.succeeded',
  'auth.login.failed',
  'auth.logout',
  'auth.session.revoked',
  'auth.session.revoked_by_admin',
  'auth.password.changed',
  'auth.password.reset_requested',
  'auth.password.reset',
  'user.created',
  'user.updated',
  'user.disabled',
  'user.deleted',
  'user.activated',
  'user.activation.reissued',
  'user.activation.rejected',
  'user.identity.linked',
  'user.identity.unlinked',
  'role.assigned',
  'role.revoked',
  'group.created',
  'group.updated',
  'group.deleted',
  'group.members.changed',
  'provider.created',
  'provider.updated',
  'provider.deleted',
  'provider.secret.rotated',
  'provider.tested',
  'provider.billing.key_set',
  'provider.billing.updated',
  'provider.billing.removed',
  'provider.billing.synced',
  'model.created',
  'model.updated',
  'model.deleted',
  'embedding_profile.created',
  'embedding_profile.updated',
  'embedding_profile.vectors_deleted',
  'embedding_provider.activated',
  'local_model.download_requested',
  'local_model.download_cancelled',
  'local_model.download_failed',
  'local_model.installed',
  'local_model.deleted',
  'local_model.loaded',
  'local_model.unloaded',
  'local_model.settings_updated',
  'kb.created',
  'kb.updated',
  'kb.deleted',
  'kb.access.granted',
  'kb.access.revoked',
  'kb.reindex.requested',
  'kb.embedding_migration.started',
  'kb.embedding_migration.completed',
  'kb.embedding_migration.failed',
  'kb.embedding_migration.cancelled',
  'assistant.created',
  'assistant.updated',
  'assistant.deleted',
  'conversation.deleted',
  'document.uploaded',
  'document.deleted',
  'document.reindex.requested',
  'document.file_opened',
  'data_source.created',
  'data_source.updated',
  'data_source.deleted',
  'data_source.oauth.started',
  'data_source.connected',
  'data_source.oauth.failed',
  'data_source.disconnected',
  'sync.requested',
  'job.retried',
  'job.cancelled',
  'mail.settings_updated',
  'mail.tested',
  'mail.sent',
  'mail.failed',
  'connectors.settings_updated',
  'connectors.settings_deleted',
  'network.egress.denied',
  'secrets.rotated',
  'setup.token_issued',
  'setup.completed',
  'setup.initialize.rejected',
  'setup.step.rejected',
  'setup.organization_set',
  'setup.mail_saved',
  'setup.mail_tested',
  'setup.administrator_set',
  'setup.code_sent',
  'setup.code_rejected',
  'admin.created_via_cli',
  'admin.password_reset_via_cli',
  'maintenance.deletions_exported',
  'maintenance.deletion_reapplied',
  'maintenance.audit_pruned',
  'maintenance.usage_pruned',
  'system.upgraded',
  'usage.price.created',
  'usage.price.updated',
  'usage.recalculate.requested',
  'usage.exported',
  'usage.limit.created',
  'usage.limit.updated',
  'usage.limit.deleted',
] as const;

export const AUDIT_TARGET_TYPES = [
  'user',
  'session',
  'group',
  'ai_provider',
  'model_config',
  'embedding_profile',
  'local_model',
  'knowledge_base',
  'assistant',
  'document',
  'data_source',
  'conversation',
  'ingestion_job',
  'sync_job',
  'mail_settings',
] as const;

export interface AuditListParams {
  action?: string;
  actor_user_id?: string;
  /** Part of the actor's name or email. */
  actor?: string;
  target_type?: string;
  target_id?: string;
  outcome?: AuditOutcome;
  /** ISO 8601 with a time zone; `from` is inclusive, `to` exclusive. */
  from?: string;
  to?: string;
  cursor?: string;
  limit?: number;
}

/** A `datetime-local` value is local time without a zone; the API wants an instant. */
export function toInstant(local: string): string | undefined {
  if (local === '') return undefined;
  const time = new Date(local);
  return Number.isNaN(time.getTime()) ? undefined : time.toISOString();
}

export const auditApi = baseApi.injectEndpoints({
  endpoints: (build) => ({
    // Read only: the log has no routes to change or delete events.
    listAuditEvents: build.query<Page<AuditEvent>, AuditListParams>({
      query: (params) => ({
        url: '/audit/events',
        params: Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined)),
      }),
      keepUnusedDataFor: 0,
    }),
  }),
});

export const { useListAuditEventsQuery } = auditApi;

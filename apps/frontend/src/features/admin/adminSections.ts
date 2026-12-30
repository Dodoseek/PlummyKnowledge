import type { MessageKey } from '../../i18n/catalogs';
import { PERMISSIONS } from '../auth/permissions';

/** The groups the settings page is divided into, in display order. */
export const ADMIN_CATEGORIES = ['ai', 'knowledge', 'access', 'integrations', 'system'] as const;
export type AdminCategory = (typeof ADMIN_CATEGORIES)[number];

export interface AdminSection {
  path: string;
  category: AdminCategory;
  title: MessageKey;
  description: MessageKey;
  permission: string;
  /** Fine-tuning most installations never need: listed apart, under "Advanced settings". */
  advanced?: boolean;
}

/**
 * Settings pages (the administration area at `/admin`), each shown only with its permission. Hiding a link is a convenience: the pages and the
 * API check the permission again on every request.
 */
export const ADMIN_SECTIONS: AdminSection[] = [
  {
    path: '/admin/users',
    category: 'access',
    title: 'admin.section.users.title',
    description: 'admin.section.users.description',
    permission: PERMISSIONS.usersRead,
  },
  {
    path: '/admin/groups',
    category: 'access',
    title: 'admin.section.groups.title',
    description: 'admin.section.groups.description',
    permission: PERMISSIONS.groupsRead,
  },
  {
    path: '/knowledge-bases',
    category: 'knowledge',
    title: 'admin.section.knowledgeBases.title',
    description: 'admin.section.knowledgeBases.description',
    permission: PERMISSIONS.knowledgeBasesManage,
  },
  {
    path: '/admin/assistants',
    category: 'knowledge',
    title: 'admin.section.assistants.title',
    description: 'admin.section.assistants.description',
    permission: PERMISSIONS.assistantsManage,
  },
  {
    path: '/admin/providers',
    category: 'ai',
    title: 'admin.section.providers.title',
    description: 'admin.section.providers.description',
    permission: PERMISSIONS.providersRead,
  },
  {
    path: '/admin/embedding-providers',
    category: 'ai',
    title: 'admin.section.embeddingProviders.title',
    description: 'admin.section.embeddingProviders.description',
    permission: PERMISSIONS.providersRead,
  },
  {
    path: '/admin/embedding-profiles',
    category: 'ai',
    title: 'admin.section.embeddingProfiles.title',
    description: 'admin.section.embeddingProfiles.description',
    permission: PERMISSIONS.providersRead,
    advanced: true,
  },
  {
    path: '/admin/usage',
    category: 'ai',
    title: 'admin.section.usage.title',
    description: 'admin.section.usage.description',
    permission: PERMISSIONS.usageRead,
  },
  {
    path: '/admin/jobs',
    category: 'system',
    title: 'admin.section.jobs.title',
    description: 'admin.section.jobs.description',
    permission: PERMISSIONS.jobsRead,
  },
  {
    path: '/admin/audit',
    category: 'system',
    title: 'admin.section.audit.title',
    description: 'admin.section.audit.description',
    permission: PERMISSIONS.auditRead,
  },
  {
    path: '/admin/mail',
    category: 'integrations',
    title: 'admin.section.mail.title',
    description: 'admin.section.mail.description',
    permission: PERMISSIONS.systemMailManage,
  },
  {
    path: '/admin/connectors',
    category: 'integrations',
    title: 'admin.section.connectors.title',
    description: 'admin.section.connectors.description',
    permission: PERMISSIONS.systemConnectorsManage,
  },
];

/** Who sees the getting-started card: it reads, and links, pages that check these permissions again. */
export const GETTING_STARTED_PERMISSIONS = [
  PERMISSIONS.providersRead,
  PERMISSIONS.knowledgeBasesManage,
  PERMISSIONS.assistantsManage,
] as const;

export function allowedAdminSections(permissions: readonly string[]): AdminSection[] {
  return ADMIN_SECTIONS.filter((section) => permissions.includes(section.permission));
}

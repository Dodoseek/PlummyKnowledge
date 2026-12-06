import type { MessageKey } from '../../i18n/catalogs';
import { PERMISSIONS } from '../auth/permissions';

export interface AdminSection {
  path: string;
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
    title: 'admin.section.users.title',
    description: 'admin.section.users.description',
    permission: PERMISSIONS.usersRead,
  },
  {
    path: '/admin/groups',
    title: 'admin.section.groups.title',
    description: 'admin.section.groups.description',
    permission: PERMISSIONS.groupsRead,
  },
  {
    path: '/knowledge-bases',
    title: 'admin.section.knowledgeBases.title',
    description: 'admin.section.knowledgeBases.description',
    permission: PERMISSIONS.knowledgeBasesManage,
  },
  {
    path: '/admin/assistants',
    title: 'admin.section.assistants.title',
    description: 'admin.section.assistants.description',
    permission: PERMISSIONS.assistantsManage,
  },
  {
    path: '/admin/providers',
    title: 'admin.section.providers.title',
    description: 'admin.section.providers.description',
    permission: PERMISSIONS.providersRead,
  },
  {
    path: '/admin/embedding-profiles',
    title: 'admin.section.embeddingProfiles.title',
    description: 'admin.section.embeddingProfiles.description',
    permission: PERMISSIONS.providersRead,
    advanced: true,
  },
  {
    path: '/admin/usage',
    title: 'admin.section.usage.title',
    description: 'admin.section.usage.description',
    permission: PERMISSIONS.usageRead,
  },
  {
    path: '/admin/jobs',
    title: 'admin.section.jobs.title',
    description: 'admin.section.jobs.description',
    permission: PERMISSIONS.jobsRead,
  },
  {
    path: '/admin/audit',
    title: 'admin.section.audit.title',
    description: 'admin.section.audit.description',
    permission: PERMISSIONS.auditRead,
  },
  {
    path: '/admin/mail',
    title: 'admin.section.mail.title',
    description: 'admin.section.mail.description',
    permission: PERMISSIONS.systemMailManage,
  },
  {
    path: '/admin/connectors',
    title: 'admin.section.connectors.title',
    description: 'admin.section.connectors.description',
    permission: PERMISSIONS.systemConnectorsManage,
  },
];

export function allowedAdminSections(permissions: readonly string[]): AdminSection[] {
  return ADMIN_SECTIONS.filter((section) => permissions.includes(section.permission));
}

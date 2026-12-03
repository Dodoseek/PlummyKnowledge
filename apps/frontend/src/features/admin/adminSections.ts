import { PERMISSIONS } from '../auth/permissions';

export interface AdminSection {
  path: string;
  title: string;
  description: string;
  permission: string;
}

/**
 * Administration pages, each shown only with its permission. Hiding a link is a convenience: the pages and the
 * API check the permission again on every request.
 */
export const ADMIN_SECTIONS: AdminSection[] = [
  {
    path: '/admin/users',
    title: 'Users',
    description: 'Invite people, block access, reset sign-in.',
    permission: PERMISSIONS.usersRead,
  },
  {
    path: '/admin/groups',
    title: 'Groups',
    description: 'Teams that share access to documents.',
    permission: PERMISSIONS.groupsRead,
  },
  {
    path: '/admin/assistants',
    title: 'Assistants',
    description: 'What each assistant knows and who can use it.',
    permission: PERMISSIONS.assistantsManage,
  },
  {
    path: '/admin/providers',
    title: 'AI providers',
    description: 'Connections to the AI services and their models.',
    permission: PERMISSIONS.providersRead,
  },
  {
    path: '/admin/embedding-profiles',
    title: 'Embedding profiles',
    description: 'How documents are prepared for search.',
    permission: PERMISSIONS.providersRead,
  },
  {
    path: '/admin/jobs',
    title: 'Jobs',
    description: 'Document processing and synchronization.',
    permission: PERMISSIONS.jobsRead,
  },
  {
    path: '/admin/audit',
    title: 'Audit log',
    description: 'Who did what and when.',
    permission: PERMISSIONS.auditRead,
  },
];

export function allowedAdminSections(permissions: readonly string[]): AdminSection[] {
  return ADMIN_SECTIONS.filter((section) => permissions.includes(section.permission));
}

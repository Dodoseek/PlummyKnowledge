import { authApi } from './authApi';

/**
 * Whether the cached session has a permission. Only for showing or hiding UI: the backend checks permissions
 * on every request and is the security boundary.
 */
export function useHasPermission(permission: string): boolean {
  const { data } = authApi.endpoints.getSession.useQueryState();
  return data?.permissions.includes(permission) ?? false;
}

const NO_PERMISSIONS: readonly string[] = [];

/** All permissions of the cached session; for UI only, like `useHasPermission`. */
export function usePermissions(): readonly string[] {
  const { data } = authApi.endpoints.getSession.useQueryState();
  return data?.permissions ?? NO_PERMISSIONS;
}

export const PERMISSIONS = {
  usersRead: 'users.read',
  usersManage: 'users.manage',
  groupsRead: 'groups.read',
  groupsManage: 'groups.manage',
  rolesRead: 'roles.read',
  rolesAssign: 'roles.assign',
  providersRead: 'providers.read',
  providersManage: 'providers.manage',
  knowledgeBasesManage: 'knowledge_bases.manage',
  dataSourcesRead: 'data_sources.read',
  dataSourcesManage: 'data_sources.manage',
  dataSourcesSync: 'data_sources.sync',
  jobsRead: 'jobs.read',
  jobsManage: 'jobs.manage',
  assistantsManage: 'assistants.manage',
  auditRead: 'audit.read',
  systemSettingsRead: 'system.settings.read',
  systemMailManage: 'system.mail.manage',
  systemConnectorsManage: 'system.connectors.manage',
  usageRead: 'usage.read',
  chatUse: 'chat.use',
} as const;

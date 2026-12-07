import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { useGetUpdateStatusQuery, type UpdateStatus } from './updatesApi';

/**
 * The release check result, only for a session with `system.settings.read` (the API checks it again); other
 * users never request it.
 */
export function useUpdateStatus(): UpdateStatus | undefined {
  const allowed = useHasPermission(PERMISSIONS.systemSettingsRead);
  const { data } = useGetUpdateStatusQuery(undefined, { skip: !allowed });
  return allowed ? data : undefined;
}

/** True when a newer release exists: the dot on the account menu and its Settings item. */
export function useUpdateAvailable(): boolean {
  return useUpdateStatus()?.update_available ?? false;
}

import { useI18n } from '../../i18n/context';
import type { Role } from './adminApi';

/** A role's name and description: translated for the built-in roles, the server's text otherwise. */
export function useRoleText() {
  const { lookup } = useI18n();
  return {
    name: (role: Pick<Role, 'key' | 'name'>) => lookup(`role.${role.key}.name`) ?? role.name,
    description: (role: Pick<Role, 'key' | 'description'>) =>
      lookup(`role.${role.key}.description`) ?? role.description,
    nameOf: (key: string) => lookup(`role.${key}.name`) ?? key,
  };
}

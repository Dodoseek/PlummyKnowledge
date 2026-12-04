import type { MessageKey } from '../../i18n/catalogs';

export interface BackTarget {
  to: string;
  label: MessageKey;
}

export const CHAT_TARGET: BackTarget = { to: '/chat', label: 'shell.backToChat' };

/** The page one level up: an item goes back to its list, an administration section to the administration. */
const PARENTS: [RegExp, BackTarget][] = [
  [/^\/admin\/users\/[^/]+\/?$/, { to: '/admin/users', label: 'shell.back.users' }],
  [/^\/admin\/groups\/[^/]+\/?$/, { to: '/admin/groups', label: 'shell.back.groups' }],
  [/^\/admin\/assistants\/[^/]+\/?$/, { to: '/admin/assistants', label: 'shell.back.assistants' }],
  [/^\/admin\/providers\/[^/]+\/?$/, { to: '/admin/providers', label: 'shell.back.providers' }],
  [/^\/admin\/[^/]+\/?$/, { to: '/admin', label: 'shell.back.admin' }],
  [/^\/knowledge-bases\/[^/]+\/?$/, { to: '/knowledge-bases', label: 'shell.back.knowledgeBases' }],
];

/** Where "back" leads from `pathname`; `null` means the chat (the top of the application). */
export function parentOf(pathname: string): BackTarget | null {
  for (const [pattern, target] of PARENTS) if (pattern.test(pathname)) return target;
  return null;
}

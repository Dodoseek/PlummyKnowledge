import { describe, expect, it } from 'vitest';

import { parentOf } from './backTarget';

describe('parentOf', () => {
  it.each([
    ['/admin/users/0b3c', '/admin/users', 'shell.back.users'],
    ['/admin/groups/7f1e', '/admin/groups', 'shell.back.groups'],
    ['/admin/assistants/a1', '/admin/assistants', 'shell.back.assistants'],
    ['/admin/providers/p1', '/admin/providers', 'shell.back.providers'],
    ['/admin/users', '/admin', 'shell.back.admin'],
    ['/admin/groups', '/admin', 'shell.back.admin'],
    ['/admin/embedding-profiles', '/admin', 'shell.back.admin'],
    ['/admin/jobs', '/admin', 'shell.back.admin'],
    ['/admin/audit', '/admin', 'shell.back.admin'],
    ['/admin/mail', '/admin', 'shell.back.admin'],
    ['/admin/mail/', '/admin', 'shell.back.admin'],
    ['/knowledge-bases/kb-1', '/knowledge-bases', 'shell.back.knowledgeBases'],
  ])('goes one level up from %s', (pathname, to, label) => {
    expect(parentOf(pathname)).toEqual({ to, label });
  });

  it.each(['/admin', '/account', '/knowledge-bases', '/assistants', '/viewer/documents/d/versions/v'])(
    'leads to the chat from %s',
    (pathname) => {
      expect(parentOf(pathname)).toBeNull();
    },
  );
});

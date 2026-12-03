import { Navigate } from 'react-router';

import { PERMISSIONS, useHasPermission } from '../auth/permissions';

/** The start page is the chat; without `chat.use`, the documents the user may read. */
export function HomeRedirect() {
  const canChat = useHasPermission(PERMISSIONS.chatUse);
  return <Navigate to={canChat ? '/chat' : '/knowledge-bases'} replace />;
}

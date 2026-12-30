import type { RouteObject } from 'react-router';

import { AssistantDetailPage } from '../features/assistants/AssistantDetailPage';
import { AssistantsAdminPage } from '../features/assistants/AssistantsAdminPage';
import { AssistantsPage } from '../features/assistants/AssistantsPage';
import { AccountPage } from '../features/account/AccountPage';
import { AdminHomePage } from '../features/admin/AdminHomePage';
import { GroupDetailPage } from '../features/admin/GroupDetailPage';
import { GroupsPage } from '../features/admin/GroupsPage';
import { UserDetailPage } from '../features/admin/UserDetailPage';
import { UsersPage } from '../features/admin/UsersPage';
import { AuditPage } from '../features/audit/AuditPage';
import { ActivatePage } from '../features/auth/ActivatePage';
import { ForgotPasswordPage } from '../features/auth/ForgotPasswordPage';
import { LoginPage } from '../features/auth/LoginPage';
import { RequireAuth } from '../features/auth/RequireAuth';
import { ResetPasswordPage } from '../features/auth/ResetPasswordPage';
import { ChatPage } from '../features/chat/ChatPage';
import { JobsPage } from '../features/jobs/JobsPage';
import { KnowledgeBasePage } from '../features/knowledge/KnowledgeBasePage';
import { KnowledgeBasesPage } from '../features/knowledge/KnowledgeBasesPage';
import { MailSettingsPage } from '../features/mail/MailSettingsPage';
import { ConnectorsPage } from '../features/connectors/ConnectorsPage';
import { EmbeddingProfilesPage } from '../features/providers/EmbeddingProfilesPage';
import { EmbeddingProvidersPage } from '../features/providers/EmbeddingProvidersPage';
import { ProviderDetailPage } from '../features/providers/ProviderDetailPage';
import { ProvidersPage } from '../features/providers/ProvidersPage';
import { ChatShell } from '../features/shell/ChatShell';
import { HomeRedirect } from '../features/shell/HomeRedirect';
import { SecondaryLayout } from '../features/shell/SecondaryLayout';
import { SetupPage } from '../features/setup/SetupPage';
import { UsagePage } from '../features/usage/UsagePage';
import { SourceViewerPage } from '../features/viewer/SourceViewerPage';
import { AppLayout } from '../layouts/AppLayout';
import { AuthLayout } from '../layouts/AuthLayout';
import { NotFoundPage } from '../pages/NotFoundPage';
import { RouteErrorPage } from '../pages/RouteErrorPage';

/** Route table shared by the browser router and tests (memory router). */
export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppLayout />,
    errorElement: <RouteErrorPage />,
    children: [
      {
        // Pages without a session: no navigation.
        element: <AuthLayout />,
        children: [
          { path: 'setup', element: <SetupPage /> },
          { path: 'login', element: <LoginPage /> },
          { path: 'activate', element: <ActivatePage /> },
          { path: 'forgot-password', element: <ForgotPasswordPage /> },
          { path: 'reset-password', element: <ResetPasswordPage /> },
        ],
      },
      {
        // Everything below needs a signed-in user (the backend enforces it on every request).
        element: <RequireAuth />,
        children: [
          {
            // The chat is the main window; everything else opens from the account menu.
            element: <ChatShell />,
            children: [
              { index: true, element: <HomeRedirect /> },
              // One route with an optional ID: a new chat keeps its page when the conversation gets its ID.
              { path: 'chat/:conversationId?', element: <ChatPage /> },
              {
                element: <SecondaryLayout />,
                children: [
                  { path: 'account', element: <AccountPage /> },
                  // Visible knowledge bases are filtered by the backend from the session's access.
                  { path: 'knowledge-bases', element: <KnowledgeBasesPage /> },
                  { path: 'knowledge-bases/:kbId', element: <KnowledgeBasePage /> },
                  // The backend lists only the assistants the session can use (ADR-005).
                  { path: 'assistants', element: <AssistantsPage /> },
                  // The backend checks access to the document on every view (SC-05).
                  { path: 'viewer/documents/:documentId/versions/:versionId', element: <SourceViewerPage /> },
                  // Admin pages hide themselves without the permission; the backend enforces it on every request.
                  { path: 'admin', element: <AdminHomePage /> },
                  { path: 'admin/users', element: <UsersPage /> },
                  { path: 'admin/users/:userId', element: <UserDetailPage /> },
                  { path: 'admin/groups', element: <GroupsPage /> },
                  { path: 'admin/groups/:groupId', element: <GroupDetailPage /> },
                  { path: 'admin/providers', element: <ProvidersPage /> },
                  { path: 'admin/providers/:providerId', element: <ProviderDetailPage /> },
                  { path: 'admin/embedding-providers', element: <EmbeddingProvidersPage /> },
                  { path: 'admin/embedding-profiles', element: <EmbeddingProfilesPage /> },
                  { path: 'admin/assistants', element: <AssistantsAdminPage /> },
                  { path: 'admin/assistants/:assistantId', element: <AssistantDetailPage /> },
                  { path: 'admin/jobs', element: <JobsPage /> },
                  { path: 'admin/audit', element: <AuditPage /> },
                  { path: 'admin/mail', element: <MailSettingsPage /> },
                  { path: 'admin/connectors', element: <ConnectorsPage /> },
                  { path: 'admin/usage', element: <UsagePage /> },
                ],
              },
            ],
          },
        ],
      },
      { element: <AuthLayout />, children: [{ path: '*', element: <NotFoundPage /> }] },
    ],
  },
];

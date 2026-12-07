# Connectors

A knowledge base can take documents from Google Drive, Microsoft 365 (SharePoint and OneDrive) or Yandex Disk
besides uploads.
An administrator connects an account, chooses folders, and the worker keeps the knowledge base in sync: new and
changed files are indexed, deleted ones removed. Access to the documents is granted on the knowledge base, as for
uploads; permissions of the source system are **not** copied.

Each connector needs an OAuth application registered by you. The redirect URI is always:

```text
<PUBLIC_URL>/api/v1/data-sources/oauth/callback
```

## Setting up the client in the interface

The usual way needs no access to the server. An administrator opens **Settings → External sources**
(`/admin/connectors`, permission `system.connectors.manage`), registers the application at the provider using the
redirect URI and the steps shown there, and pastes the client ID, the client secret and, for Microsoft 365, the
tenant. The administrator's own password confirms the change. The secret is stored encrypted (it needs the key
ring, `SECRETS_KEYRING_FILE`) and is never shown again. The change applies at once, without a restart.

- Leave the secret empty to keep the stored one; a new client ID or tenant needs its secret.
- A new client ID or tenant, or removing the client, disconnects every source of that type: connect them again.
  A new secret for the same client (rotation) keeps them connected.
- A client set in the server configuration (below) wins for its type and is only shown on the page. Yandex Disk
  has no server configuration: its client is set on this page only.

## Client in the server configuration

Instead of the page, the operator can fix the client in the configuration. Client IDs go into `deploy/prod/.env`; client secrets are files passed to `backend` and `worker` with an override,
for example `compose.connectors.yaml`:

```yaml
services:
  backend:
    environment:
      GOOGLE_OAUTH_CLIENT_SECRET_FILE: /run/secrets/google_oauth_client_secret
    secrets: [google_oauth_client_secret]
  worker:
    environment:
      GOOGLE_OAUTH_CLIENT_SECRET_FILE: /run/secrets/google_oauth_client_secret
    secrets: [google_oauth_client_secret]

secrets:
  google_oauth_client_secret:
    file: ./deploy/prod/secrets/google_oauth_client_secret
```

For Microsoft 365 use `MICROSOFT_OAUTH_CLIENT_SECRET_FILE` and a `microsoft_oauth_client_secret` file the same
way. The services run as uid `10001`: make the file readable by it (`chown 10001` and `chmod 0400` as root). Start
with `-f compose.prod.yaml -f compose.connectors.yaml`. `GET /api/v1/system/settings` then shows the connector
as configured, with the redirect URI it expects.

## Google Drive

1. In Google Cloud Console create a project, enable the **Google Drive API** and configure the OAuth consent
   screen:
   - **Internal** (Google Workspace): no verification by Google is needed;
   - **External**: the `drive.readonly` scope is restricted. Until the app is verified, only test users can
     connect, and their refresh tokens expire after 7 days.
2. Create an OAuth client of type **Web application** with the redirect URI above.
3. Enter the client ID and secret in **Settings → External sources**, or set `GOOGLE_OAUTH_CLIENT_ID` in `.env`,
   save the client secret as described above and restart.

## Microsoft 365

1. In the Entra admin center register an application (**single tenant**), platform **Web**, with the redirect URI
   above, and create a client secret.
2. Add Microsoft Graph **delegated** permissions `Files.Read.All`, `Sites.Read.All`, `User.Read` and
   `offline_access`, then **Grant admin consent**.
3. Enter the client ID, the tenant (GUID or domain; `common`, `organizations` and `consumers` are refused) and the
   secret in **Settings → External sources**, or set `MICROSOFT_OAUTH_TENANT_ID` and `MICROSOFT_OAUTH_CLIENT_ID` in
   `.env`, save the client secret as described above and restart.

Entra client secrets expire: renew yours before that date, or token refresh stops working.

## Yandex Disk

1. At <https://oauth.yandex.ru>, signed in with the organization's account, create an app of the type **For API
   access or debugging** (Для доступа к API или отладки). Yandex fixes its redirect URI to its own code page,
   `https://oauth.yandex.ru/verification_code` (shown on the settings page): there is nothing to enter. Apps for
   user authorization do not get Disk rights.
2. Under data access add Yandex Disk REST API: **Read all of Yandex Disk** (`cloud_api:disk.read`) and **Access to
   information about Yandex Disk** (`cloud_api:disk.info`).
3. Enter the ClientID and Client secret in **Settings → External sources**.

Yandex Disk has no change feed. A Yandex source checks the Disk every 60 minutes by default (other sources: 15)
and, when anything on the Disk changed, lists the chosen folder again; only changed files are downloaded.
See [ADR-040](../adr/0040-yandex-disk-connector.md).

## Connecting a source

On a knowledge base page, in **External sources**, choose the provider, add the source, click **Connect Google
account**, **Connect Microsoft account** or **Connect Yandex account** and sign in, then pick folders (or SharePoint sites and libraries). Yandex
opens its consent page in a new tab and then shows a confirmation code: paste it into the **Confirmation code** field
of the source and click **Connect** (5 tries within 10 minutes, then start again). The first sync starts; **Sync now**
runs another one. Progress is visible on the page and on the **Jobs** page of the user menu (type `sync`); the
scheduler syncs every source regularly and reconciles it once a day.

**Use a dedicated service account.** The token can read everything the signed-in account can read, whatever
folders you pick in the app. Share only the needed folders or libraries with that account.

## Disconnecting

**Disconnect** on the source removes the stored token, and for Google and Yandex also revokes it at the provider
(every Yandex connection is its own device, so only its tokens are revoked; all access of the app can be removed at
<https://id.yandex.ru/security>). Microsoft does
not allow revoking a single token: remove the consent at <https://myapps.microsoft.com> or for the enterprise
application in Entra. If a token is revoked on the provider's side, the source goes to `error`
(`connector_auth_revoked`); connect it again.

No allowlist entries are needed: Google, Microsoft and Yandex are public services, and their hosts are fixed in the code.

# Single sign-on (OpenID Connect)

PlummyKnowledge can let people sign in through your organization's identity provider (IdP) with OpenID Connect
([ADR-026](../adr/0026-oidc-single-sign-on.md)). One provider per installation; any OpenID Connect 1.0 provider
with discovery works, there is no provider-specific code. The login page then shows **Sign in with …** next to (or
instead of) the password form.

How it works, in short:

- Authorization Code flow with PKCE (S256), a one-time `state` bound to the browser by a cookie, and a `nonce`.
- ID tokens must be signed with `RS256`, `PS256` or `ES256`; issuer, audience, lifetime and nonce are checked.
- A user is matched by the provider's issuer and subject. The **first** sign-in links the account by email and
  requires `email_verified = true` from the provider.
- Codes and tokens of the provider stay on the server: they are never stored, logged or sent to the browser.

## 1. Register a client in your IdP

Register a **confidential** web client (with a client secret) with:

| Setting | Value |
|---|---|
| Grant | Authorization Code (PKCE S256 is always sent) |
| Redirect URI | `<PUBLIC_URL>/api/v1/auth/oidc/callback`, exactly |
| Scopes | `openid email profile` (default of `OIDC_SCOPES`) |
| Client authentication | `client_secret_basic` (HTTP Basic at the token endpoint) |

The ID token must carry `email` and `email_verified`. Use an issuer that belongs to your organization only: a
multi-tenant authority shared with other organizations is not supported.

### Keycloak

- Issuer: `https://<keycloak-host>/realms/<realm>`.
- Clients → Create client → OpenID Connect; **Client authentication** on, **Standard flow** on, other flows off.
- Valid redirect URIs: the redirect URI above. Advanced → *Proof Key for Code Exchange Code Challenge Method*:
  `S256`.
- The client secret is on the **Credentials** tab.
- Keycloak issues `email_verified` from the user's *Email verified* flag: turn it on for your users, or use
  *Verify email* in the realm.

### Google Workspace

- Issuer: `https://accounts.google.com`.
- Google Cloud console → APIs & Services → Credentials → *OAuth client ID*, type **Web application**, with the
  redirect URI above. Set the OAuth consent screen to **Internal**, so only accounts of your Workspace can sign in.
- Google's issuer is shared by every Google account: set `OIDC_ALLOWED_EMAIL_DOMAINS` to your Workspace domains so
  that a personal Gmail account cannot be linked, and keep `OIDC_PROVISIONING=link_only` unless you need `auto`.

### Microsoft Entra ID

- Issuer: `https://login.microsoftonline.com/<tenant-id>/v2.0`, with your tenant ID. `common` and
  `organizations` are not supported.
- App registrations → New registration → platform **Web** with the redirect URI above; Certificates & secrets →
  new client secret; Token configuration → add the optional `email` claim to the ID token.
- **Known limitation:** Entra ID does not issue the standard `email_verified` claim, which the first sign-in
  requires. Until this is resolved, a first sign-in through Entra ID is refused with *The identity provider has
  not confirmed your email address* (`oidc_email_unverified`). Use another provider in front of Entra (for
  example Keycloak brokering Entra), or keep password sign-in for these users.

## 2. Configure PlummyKnowledge

Non-secret values go into `deploy/prod/.env` (`compose.prod.yaml` passes them to `backend`):

```dotenv
OIDC_ISSUER=https://keycloak.example.com/realms/corp
OIDC_CLIENT_ID=plummy
OIDC_DISPLAY_NAME=Corp SSO
OIDC_PROVISIONING=link_only
OIDC_ALLOWED_EMAIL_DOMAINS=example.com
```

The client secret is a file passed with an override, for example `compose.sso.yaml`:

```yaml
services:
  backend:
    environment:
      OIDC_CLIENT_SECRET_FILE: /run/secrets/oidc_client_secret
    secrets: [oidc_client_secret]

secrets:
  oidc_client_secret:
    file: ./deploy/prod/secrets/oidc_client_secret
```

Make the file readable by uid `10001` (`chown 10001` and `chmod 0400` as root) and start with
`-f compose.prod.yaml -f compose.sso.yaml`.

| Variable | Meaning |
|---|---|
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` | Required together; `https` in production |
| `OIDC_DISPLAY_NAME` | Text of the login button (default `SSO`) |
| `OIDC_SCOPES` | Must include `openid` (default `openid email profile`) |
| `OIDC_PROVISIONING` | `link_only` (default): only users created in **Users** can sign in. `auto`: a first sign-in from an allowed domain creates an active `member` without a password |
| `OIDC_ALLOWED_EMAIL_DOMAINS` | Domains a first sign-in may come from; required with `auto` |
| `PASSWORD_LOGIN_ENABLED` | `false` turns password sign-in and activation links off |

An IdP inside your network (Keycloak or Authentik on an internal address) needs an allowlist entry in the
instance configuration file, as for local models:

```toml
[[network.allowlist]]
name           = "corporate-idp"
url            = "https://keycloak.internal.example.com"
purposes       = ["identity"]
provider_types = ["oidc"]
allowed_cidrs  = ["10.20.0.0/24"]
```

Check the configuration from the server: it reads discovery through the network policy and prints the redirect
URI to register.

```bash
docker compose -f compose.prod.yaml --env-file deploy/prod/.env exec backend python -m plummy.cli oidc check
```

`GET /api/v1/system/settings` shows the `auth` section with the same redirect URI.

## 3. Roll out

1. In `link_only`, create the users in **Users** first; their email must equal the verified email in the IdP.
   Invited users become active on their first sign-in through the IdP.
2. Sign in once through the IdP as an administrator.
3. Only then, if you want, set `PASSWORD_LOGIN_ENABLED=false` and restart `backend`.

## 4. Day-to-day

- The user page in **Users** shows whether the account has a password and its linked identities. **Unlink** ends
  the user's sessions opened through the IdP; the next sign-in links the account again by its verified email.
  Unlinking corrects a wrong link: to block someone, **disable** the user.
- Blocking a user in the IdP does not end sessions already open in PlummyKnowledge: disable the user here as well.
- `/account` shows how each session was opened (password or identity provider).
- Audit events `auth.login.succeeded` and `auth.login.failed` carry `details.method`; linking and unlinking are
  `user.identity.linked` and `user.identity.unlinked`.

## 5. Troubleshooting

| Message on the login page | Cause |
|---|---|
| Sign-in through the identity provider failed | IdP unreachable or refused the code, the sign-in took over 10 minutes, it was finished in another browser, or the ID token did not pass the checks. Run `oidc check` |
| Sign-in was cancelled at the identity provider | The user declined at the IdP |
| There is no account for you on this instance yet | `link_only` and no user with that email, or the domain is not in `OIDC_ALLOWED_EMAIL_DOMAINS` |
| The identity provider has not confirmed your email address | `email_verified` is missing or `false` in the ID token |
| Your account is disabled | The user is disabled in **Users** |

If the IdP is down and password sign-in is off: set `PASSWORD_LOGIN_ENABLED=true`, restart `backend`, and if
needed reset an administrator's password with `python -m plummy.cli admin reset-password`.

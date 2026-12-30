# Configuration

PlummyKnowledge is configured by the server administrator, not through the web app. There are three places:

| Where | What |
|---|---|
| `deploy/prod/.env` | Plain settings: public address, storage, limits, connector client IDs |
| `deploy/prod/secrets/` | Secrets as files, created by `deploy/prod/init-secrets.sh` |
| Instance configuration file (`CONFIG_FILE`, TOML) | The outbound network allowlist |

Invalid configuration stops the service at start with a message that names the setting but never its value.
After a change, apply it with:

```bash
docker compose -f compose.prod.yaml --env-file deploy/prod/.env up -d --wait
```

`GET /api/v1/system/settings` (for administrators) shows the effective, non-secret configuration: limits,
storage, the allowlist, whether connectors and the key ring are configured.

## Main settings

| Variable | Default | Meaning |
|---|---|---|
| `PUBLIC_URL` | — (required) | The `https://` origin of the web app. Requests that change data are accepted only from this origin |
| `PLUMMY_SERVER_NAME` | — | Host name Nginx serves |
| `PLUMMY_BIND_ADDRESS`, `PLUMMY_HTTP_PORT`, `PLUMMY_HTTPS_PORT` | `0.0.0.0`, `80`, `443` | Where Nginx listens. Port 80 only redirects to HTTPS |
| `PLUMMY_TLS_CERT`, `PLUMMY_TLS_KEY` | `deploy/prod/certs/…` | Certificate chain and key |
| `SETUP_MODE` | `web` | `cli_only` disables the setup wizard; the first administrator is created with the CLI |
| `LOG_LEVEL` | `INFO` | Logs are JSON lines on stdout. Secrets, tokens, passwords, document text and prompts are never logged |

## Storage

| Variable | Default | Meaning |
|---|---|---|
| `STORAGE_BACKEND` | `s3` | `s3`, or `local` for a volume on the single host |
| `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `S3_PREFIX` | built-in server | External storage: `https` endpoint without a path; the prefix lets several installations share a bucket |

S3 keys are the files `s3_access_key_id` and `s3_secret_access_key` in `deploy/prod/secrets/`. Storage on a plain
`http` or internal address must be allowed in the instance configuration file (the built-in server already is).

## Limits

| Variable | Default | Meaning |
|---|---|---|
| `UPLOAD_MAX_BYTES` | 50 MB | Largest upload. Keep `PLUMMY_CLIENT_MAX_BODY_SIZE` (Nginx) a little higher |
| `CHAT_GENERATION_TIMEOUT_SECONDS` | `120` | Hard limit for one answer, retrieval included. Keep `PLUMMY_STREAM_READ_TIMEOUT` (Nginx) longer |
| `CHAT_MAX_CONCURRENT_GENERATIONS` | `32` | Answers generated at the same time by the whole installation, 1–10 000 (each user has at most 2). Beyond it a message gets `429` |
| `RATE_LIMIT_GENERAL_PER_MINUTE` | `300` | API requests per minute per user (per IP without a session), 10–100 000 |
| `SESSION_IDLE_TTL`, `SESSION_ABSOLUTE_TTL` | `86400`, `604800` | Session lifetimes in seconds (idle: 5 min – 30 days, absolute: 1 h – 90 days) |
| `WORKER_CONCURRENCY` | `2` | Processes in each `worker` container |
| `AUDIT_RETENTION_DAYS` | `365` | Age after which `maintenance prune-audit` deletes audit records (minimum 30) |
| `USAGE_EVENTS_RETENTION_DAYS` | `400` | Age after which `maintenance prune-usage` deletes AI usage events (minimum 35) |
| `USAGE_ROLLUPS_RETENTION_DAYS` | `1830` | Age after which `maintenance prune-usage` deletes daily usage sums (minimum 35) |
| `*_CPUS`, `*_MEMORY_LIMIT` | per service | Resource limits, for example `INGESTION_MEMORY_LIMIT=4g` |
| `REDIS_MAXMEMORY` | `384mb` | Redis memory ceiling, about 75 % of `REDIS_MEMORY_LIMIT`: at the ceiling Redis refuses writes instead of being killed |
| `PLUMMY_CONN_PER_IP` | `100` | Open requests per client address at Nginx (each HTTP/2 stream counts); beyond it `429` |

The optional built-in embedding model has its own variables: `EMBEDDINGS_CPUS`, `EMBEDDINGS_MEMORY_LIMIT` and
`MODEL_AUTO_UNLOAD_TIMEOUT` ([Local models](local-models.md)).

Sign-in attempts, the number of simultaneous answers per user (2) and parser limits are fixed in the code.

## Connectors

`GOOGLE_OAUTH_CLIENT_ID`, `MICROSOFT_OAUTH_CLIENT_ID` and `MICROSOFT_OAUTH_TENANT_ID` go into `.env`; client
secrets are files. See [Connectors](connectors.md).

## Outgoing mail

Mail carries the setup wizard's confirmation code, invitations, notices of a changed sign-in address and
password reset links ("Forgot password?" on the sign-in page). Without mail there is no password reset: an
administrator issues a new activation link or uses `plummy.cli admin reset-password`.

Usually mail is entered in the setup wizard and changed in **Settings → Mail** (permission
`system.mail.manage`, confirmed with the administrator's password). The settings are kept in the database and
the relay password is encrypted with the key ring. The variables below are the alternative: when `SMTP_HOST` is
set, the server configuration wins and the web interface only shows and tests it. `SMTP_CA_FILE`, `PUBLIC_URL`
and the allowlist apply in both cases.

| Variable | Default | Meaning |
|---|---|---|
| `SMTP_HOST` | — | Host name of the organization's relay. Setting it makes the server configuration the mail settings |
| `SMTP_PORT` | `587` (`465` with `tls`) | Relay port |
| `SMTP_SECURITY` | `starttls` | `starttls` or `tls` (implicit TLS). There is no unencrypted mode and certificates are always checked |
| `SMTP_FROM` | — (required with `SMTP_HOST`) | Sender, `kb@example.com` or `PlummyKnowledge <kb@example.com>` |
| `SMTP_USERNAME` | — | Relay account; its password is the file named by `SMTP_PASSWORD_FILE` |
| `SMTP_CA_FILE` | — | Extra trusted CA certificates (PEM) for a relay with a private CA |

The messages are sent by the `worker-mail` service (queue `mail` only) and link to `PUBLIC_URL`. A link works once, for
30 minutes, and resetting the password signs the user out everywhere. A relay on an internal address needs an
allowlist entry `smtp://host:port` (or `smtps://`) with `purposes = ["mail"]`. Check the setup with
`python -m plummy.cli mail check --send-to <your address>` in the `backend` container. Details:
[DEPLOYMENT.md §7.7](../DEPLOYMENT.md).

## Network allowlist

Every outbound connection of the application (AI providers, connectors, storage, identity provider, mail relay) is
checked: addresses in private, loopback, link-local and metadata ranges are refused unless an entry of the instance configuration file allows
them. The production file is `deploy/prod/plummy.toml` (another file: `PLUMMY_CONFIG_FILE` in `.env`):

```toml
[[network.allowlist]]
name           = "local-ollama"          # a label for logs and errors
url            = "http://ollama:11434"   # scheme, host and port that may be used
purposes       = ["llm", "embedding"]    # llm, embedding, connector, storage, identity, mail
provider_types = ["ollama"]              # optional: which provider types may use it
allowed_cidrs  = ["172.30.210.0/24"]     # addresses the host name may resolve to
```

Keep `allowed_cidrs` as narrow as possible. The service refuses to start if a range includes the addresses of
PostgreSQL or Redis, or link-local, metadata, multicast or unspecified addresses. The file is empty by default apart from the built-in S3 server. A typical use is
a [local model](local-models.md).

## Secrets

Never put secret values into `.env` or into environment variables: use files and the `*_FILE` variables. The key
ring (`keyring.json`) encrypts provider keys and connector tokens stored in the database; how to rotate it is in
[Operations](operations.md#key-ring-rotation). API keys entered in the web app are write-only: the API never
returns them.

## Reference

Every variable, including development-only ones, is listed in [`.env.example`](../../.env.example) and
[DEPLOYMENT.md §0, §3](../DEPLOYMENT.md).

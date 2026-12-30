# Changelog

All notable changes for administrators, users and integrators of PlummyKnowledge are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/). From 1.0.0 the project
follows [Semantic Versioning](https://semver.org/) with respect to the public contract defined in
[ADR-025](docs/adr/0025-semver-and-contract-stability.md): REST API and SSE, audit events, CLI, configuration,
`compose.prod.yaml` with `deploy/scripts/`, and the backup format. Versions 0.2.0 and 0.3.0 were not released
separately.

## [Unreleased]

## [1.5.0] - 2026-12-30

### Added

- An existing knowledge base can move to another embedding model without a new knowledge base
  (`/embedding-migrations`). Search keeps using the current model while the vectors of the new one are built;
  the knowledge bases and their assistants then switch at the same moment. The previous vectors stay, so going back
  needs no new embeddings; they can be deleted once nothing uses them
  (`GET`/`DELETE /embedding-profiles/{id}/vectors`). In the app: "Embedding model" in the settings of a knowledge
  base, and "Vectors" on the embedding profiles page.
- Optional local embedding model BGE-M3: multilingual, 1024 dimensions, no external API
  (`/settings/embedding-providers`). Nothing is downloaded until an administrator asks for it (2.28 GB from the
  official repository, a fixed revision with checked SHA-256). The model is loaded into memory by the first request,
  leaves it after 10 idle minutes or on request, and can be deleted from the disk and downloaded again. It is
  managed on the new "Embedding models" page of the settings, which shows the files and the memory separately.
  The model runs in its own container, `embedding-service`, which starts only with the Compose profile
  `local-embeddings`; without the profile nothing changes for an installation. New settings in `deploy/prod/.env`:
  `EMBEDDINGS_CPUS`, `EMBEDDINGS_MEMORY_LIMIT`, `EMBEDDING_THREADS`, `EMBEDDING_MAX_CONCURRENCY`,
  `EMBEDDING_QUEUE_SIZE`, `EMBEDDING_DEVICE` and `MODEL_AUTO_UNLOAD_TIMEOUT`. `upgrade.sh` keeps the profile of a
  running service.
- A default embedding model for new knowledge bases: `embedding_profile_id` may be omitted in
  `POST /knowledge-bases` once one is chosen. It is chosen on the same page.

### Changed

- Indexing a very large document no longer fails when its embeddings take longer than one background task may run:
  the job returns to the queue and goes on where it stopped, without using up an attempt.

### Security

- The document parser image (`worker-ingestion`) uses transformers 5.27.1, which fixes CVE-2026-145808, together
  with huggingface-hub 2.8 and docling-ibm-models 4.0.6. The vulnerable part, the model server of transformers, is
  never started here, and the container has no internet access.

## [1.4.0] - 2026-12-21

### Changed

- New logo: a document with a green dot on a dark tile with a violet-to-mint ring, beside the PlummyKnowledge
  name. It replaces the purple square with the open book in the app and in the browser tab, and looks the same in
  the light and dark themes.

### Fixed

- Long PDFs no longer keep part of a footer such as "12 of 2882" in the text. When the text layer listed the
  footer right after the header, it was not recognized as a running line: its page number was cut off and "of
  2882" stayed glued to a paragraph. Running lines and page numbers are now found by their place on the page as
  well. PDFs indexed before are read again when you reindex them (PDF parser revision 3).

## [1.3.0] - 2026-12-08

### Changed

- A cited source no longer opens over the chat. On a wide screen (from 992 px) the source panel takes its own
  column beside the conversation: the chat narrows smoothly and stays readable, the message box stays in use, and
  the passage being read keeps its place. Drag the panel's edge (or use the arrow keys on it) to change its width;
  the browser remembers it, and a double click restores the default. Another citation switches the panel's content
  without closing it; Esc or the close button closes it and returns the focus to the citation. In Arabic the panel
  opens on the left. On narrower screens the panel still opens over the chat, full screen on a phone.
- The browser tab shows the product mark from the logo — the purple square with the open book — instead of the
  old round icon.

## [1.2.2] - 2026-12-08

### Fixed

- On a phone, the empty message box under the chat is no longer about 200 px tall after opening a conversation
  until something is typed: it fits the placeholder. The box also fits again when the screen is turned or the
  window is resized.

## [1.2.1] - 2026-12-07

### Changed

- The README (English and Russian) is rewritten for people new to the project: what PlummyKnowledge is and who it
  is for, screenshots of the chat with a cited source and of the Getting started card, features, the demo, server
  installation, first steps, connectors, upgrade and backup, and an FAQ. The architecture diagrams moved out of the
  README; [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) describes the internals.
- The installation guide checks out the latest release, `v1.2.1`, instead of `v0.5.0`.

## [1.2.0] - 2026-12-07

### Upgrade notes

- 1.1.0 has no upgrade script yet: check out the new release first (`git fetch --tags && git checkout v1.2.0`),
  then run `sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups`
  ([docs/guides/upgrade.md](docs/guides/upgrade.md)).

### Added

- Upgrade with one command (ADR-041): `sudo sh deploy/scripts/upgrade.sh X.Y.Z --backup-dir DIR` reads the running
  version and refuses a downgrade, the same version or a path from before 0.5.0, gets the new images while the old
  version still serves, checks the configuration of every service in the new images, prints the release notes
  between the two versions, then stops Nginx, the workers and the scheduler, backs up, migrates and starts the new
  version. A failure or an interruption after the backup rolls back by itself: the previous code, `.env` and images,
  and the database from the backup. `--check` runs the checks and prints the notes without changing anything.
  New CLI commands: `upgrade check-path`, `upgrade notes`, `upgrade record-version`.
- Release images: every release publishes `backend`, `worker-ingestion`, `web`, `postgres`, `redis` and `versitygw`
  to `ghcr.io/dodoseek/plummyknowledge` with tags `X.Y.Z` and `X.Y`, signed with cosign (keyless) and with build
  provenance; `upgrade.sh` pulls them and verifies the signatures when `cosign` is installed
  (`PLUMMY_IMAGE_SOURCE=build` builds from the tag instead). `compose.prod.yaml` takes the images from
  `PLUMMY_IMAGE_PREFIX` and `PLUMMY_IMAGE_TAG`.
- New version notice (off by default): with `UPDATE_CHECK_ENABLED=true` a background task asks the GitHub API for
  the newest stable release every 6 hours, and administrators with `system.settings.read` see a banner on the
  Settings page and a dot on the account menu. API: `GET /api/v1/system/updates`. The Settings page also shows the
  installed version.
- The installed version is recorded in the database by `migrate` (migration `0035`, `instance_state.installed_version`
  and `installed_at`); a version change is the audit event `system.upgraded` with `from` and `to`.
- CI upgrades the latest release with data to every change and checks that the data is still there, after a
  deliberately failed upgrade has rolled back.

- The interface and the emails speak 17 languages (ADR-029): besides English and Russian, Spanish, German, French,
  Portuguese (Brazil), Japanese, Italian, Dutch, Polish, Turkish, Ukrainian, Korean, Chinese (Simplified `zh-Hans`
  and Traditional `zh-Hant`), Arabic and Indonesian. Each user picks the language in the account menu; before sign-in
  it follows the browser (`zh-TW` and `zh-HK` get Traditional Chinese, `zh-CN` Simplified). Arabic turns the whole
  interface right to left. Japanese, Korean, Chinese and Arabic text uses the system fonts of its script. Only
  English is part of the app bundle; another language is downloaded when it is chosen. Invitations,
  password reset, setup codes and the other emails go out in the recipient's language. The new translations are
  machine translations awaiting review by native speakers ([docs/guides/translations.md](docs/guides/translations.md)).
  API: `locale` (`PATCH /auth/me`, the setup wizard) also accepts a script subtag, such as `zh-Hant`
  (migration `0034`).

- Yandex Disk as a third external source (ADR-040). An administrator registers an app of the type “For API access
  or debugging” at oauth.yandex.ru and enters its ClientID and secret in **Settings → External sources** (there are
  no environment variables for Yandex); then a knowledge base takes a Yandex Disk folder like a Google Drive one:
  connect a Yandex account, choose a folder, and its files are indexed, kept in sync and searchable. Such an app
  cannot send the browser back to the application: Yandex opens in a new tab and shows a confirmation code, which
  the user pastes into the source card (5 tries within 10 minutes). The app asks for `cloud_api:disk.read` (the whole Disk of the
  account: use a dedicated account) and `cloud_api:disk.info`. Every connection is its own Yandex device, so
  Disconnect, deleting the source and reconnecting revoke its tokens at Yandex. Yandex Disk has no change feed: a
  source checks the Disk every 60 minutes by default and, when something changed, lists the folder again,
  downloading only changed files. API: source type `yandex_disk` in `POST /data-sources` (without
  `sync_interval_minutes` the interval is 60 minutes for it, 15 for the others), `PUT /connectors/yandex_disk`,
  `connectors.yandex_disk` in `GET /system/settings` (its `redirect_uri` is Yandex's code page). `POST
  /data-sources/{id}/oauth/start` also returns `completion` (`redirect` or `code`) and, for `code`, the `state`; the
  new `POST /data-sources/{id}/oauth/code` takes `{state, code}` and answers `422 oauth_code_invalid` with
  `attempts_left` or `409 oauth_not_pending`. Migration `0033`.
- Attribution in the interface: a GitHub link to the project's source code next to the version (in the account
  menu and at the bottom of the sign-in and setup pages), and a link to the author's site (“Made by PlummyCode”,
  plummycode.ru) next to the disclaimer under the chat input. Both open in a new tab without sending a referrer. An installation can hide the author's
  link at build time with `VITE_SHOW_AUTHOR_LINK=false` (`PLUMMY_SHOW_AUTHOR_LINK` in `compose.prod.yaml`); the
  repository link always stays.
- A chat answer is written to the end even when the user leaves the page, switches to another conversation or loses
  the connection (ADR-039). Only the Stop button stops it (and the 120-second hard timeout, as before). Coming back
  to the conversation shows the finished answer, or the answer still being written with the text so far, live,
  with the Stop button. In the sidebar, a conversation whose answer is being written has a spinner. A dropped stream
  is followed again from its last event. A new message in a conversation that is still being answered is refused
  with `409 generation_in_progress`. Tokens are spent and counted for the whole answer, also after the user left;
  spending limits (ADR-031) apply as before. When the API stops, answers being written are saved as failed with the
  new error code `interrupted`. API: SSE frames have an `id:` line; new route
  `GET /chat/runs/{generation_run_id}/stream` (owner only, `Last-Event-ID`; `409 generation_finished` when the
  answer is done and its events expired); conversations have a new field `generating`, messages
  `generation_run_id`. The answer's events are kept in Redis while it is written and for 10 minutes after.
- The model can be switched right in the chat, like in Claude.ai (ADR-038). An administrator adds other chat models
  to an assistant ("Other models to choose in the chat"); people see the answering model under the message box and
  pick another one from the list. The choice is kept in the conversation; a model that is disabled or taken off the
  assistant falls back to the main one. The backend accepts only the assistant's own enabled models: anything else is
  refused with `422 model_not_allowed` before the question is saved or a provider is called. Next to the model a ring
  shows how much of the monthly spending limits that apply to the next message is used (organization, the model's
  provider, the assistant, one's own); a click lists only the limits that are set, one line each, such as "This
  model's provider $0.10 of $2.00 · 5%", with a bar, under the period's title ("Monthly") and reset time, which
  appear only when a limit of that period is set. Amounts are shown only for one's own limit (or with
  `usage.read`), otherwise only the percentage; without limits there is no ring. API: assistants have new
  fields `extra_model_config_ids` and `models`; `POST /chat/stream` accepts `model_config_id`; conversations have
  `model_config_id`; new route `GET /me/usage/limits`. Migration `0032`.
- Conversations get a short meaningful title after their first answer, like in ChatGPT and Claude (ADR-037): the
  assistant's model names the conversation from the question and the answer only (no document text), in the
  language of the question, up to 80 characters. A title the user set (renaming, or a title given at creation) is
  never replaced. If the model fails, times out, returns nothing usable or a hard spending limit is used up, the
  title from the first question stays. The call is counted in usage statistics and limits as the new operation
  `conversation_title` ("Conversation titles"). API: the chat stream sends a new `conversation_title` event
  `{ conversation_id, title }` after `message_complete`; conversations have a new field `title_source`
  (`auto` | `generated` | `user`). Migration `0031`.
- Scanned PDFs are indexed (ADR-035): pages without a text layer are recognized with OCR (RapidOCR on onnxruntime,
  printed Russian and English text, models built into the `worker-ingestion` image, no network). Ordinary PDFs are
  not slowed down: OCR runs only when some pages have no text layer. Up to 50 scanned pages per document with a
  10-minute limit; new job error codes `ocr_page_limit_exceeded` and `ocr_timeout`. When recognition runs out of
  time or memory, the pages that do have a text layer are still indexed. Look-alike Cyrillic and Latin letters
  that OCR mixes inside a word are put back into one script, so recognized words are found by search. **Upgrade:**
  rebuild the ingestion image (`docker compose build worker-ingestion`, about 80 MB larger); recognition needs up
  to ~2 GB of memory within `INGESTION_MEMORY_LIMIT`. Scans that failed with `no_text` before can be retried on the
  Jobs page.
- Quoting in the chat, as in Claude.ai and ChatGPT: selecting text inside one message (an answer or a question)
  shows a small toolbar with "Start a new chat", "Quote" and "Copy". "Quote" puts the text above the message box
  (removable with ×) and sends it with the question as a Markdown block quote (`> …`, API_CONTRACTS.md §3.1);
  "Start a new chat" opens a new conversation with the same assistant and the quote ready; "Copy" copies the
  text without citation markers. The toolbar goes away with the selection, on a click elsewhere, Esc or
  scrolling; Tab moves into it and arrows between its buttons. A saved question shows its quote as a block above
  it, and a title taken from the first question leaves the quote out. No API change.
- External sources are set up in the interface (ADR-034): **Settings → External sources** (`/admin/connectors`,
  new permission `system.connectors.manage`, Administrator only) takes the OAuth client of Google Drive and the
  Entra ID application of Microsoft 365 with step-by-step instructions and the redirect URI to register; no server
  access or restart is needed. The administrator's password confirms a change; the client secret is stored
  encrypted (key ring required) and never returned. A new client ID or tenant, or removing the client, disconnects
  the sources of that type (connect them again); a new secret alone keeps them. `GOOGLE_OAUTH_*` and
  `MICROSOFT_OAUTH_*` still work and win over the page. New endpoints `GET /api/v1/connectors`,
  `PUT /api/v1/connectors/{type}`, `POST /api/v1/connectors/{type}/delete`, audit events
  `connectors.settings_updated` and `connectors.settings_deleted`, migration `0029`. A knowledge base page now
  explains where a missing connector is set up and links administrators there.
- A "Knowledge bases" card on the settings page (`/admin`) for people with `knowledge_bases.manage`; it opens
  the knowledge base list.
- "Open PDF at page N" in the source viewer and the chat's source panel (ADR-032): a cited passage of a PDF opens
  the original file in the browser's own PDF viewer, in a new tab, at the cited page. New endpoint
  `GET /api/v1/documents/{id}/versions/{version_id}/file` (PDF only, the knowledge base `read` access of the
  viewer, `409 original_not_viewable` for other formats), new viewer field `version.original_viewable` and audit
  event `document.file_opened`. The file is served in a CSP sandbox with its own origin. **Upgrade:** a custom
  Nginx in front of the API must not add the application's CSP to this path (see `deploy/nginx/`).
- A new look based on the PlummyKnowledge design system (docs/design/stitch-prompt.md): calmer surfaces, one plum
  accent, flat cards with thin borders and status colors that stay readable in both themes. Buttons follow one
  hierarchy (main, secondary, danger), wrap instead of leaving their card and take the full width on a phone;
  form fields are 44 px high, and every control shows a visible focus ring. A theme switcher (light, dark or
  the system's choice) sits next to the language on the pages before sign-in, in the account menu and in the
  new Appearance card of My account; the choice is kept in the browser. Code, IDs and commands use the bundled
  Spline Sans Mono font; only the font weights and Latin subsets the interface uses are shipped.
- The knowledge base page is split into tabs: Documents, Search, External sources, Settings and Access (the last
  two with manage access). The open tab is part of the address (`?tab=search`), so a link or a reload opens it,
  and returning from a data source's OAuth consent opens External sources.
- AI usage accounting, first part (ADR-031, migration `0024`): every call to an AI provider (chat answers, query
  and document embeddings, embedding profile tests, evaluation) leaves one usage event with the provider's own
  token counters, the status (`succeeded`, `failed` with a typed code, `cancelled`) and whom it served, never any
  text. A failed or stopped call is counted too. Hourly and daily sums are rebuilt every 5 minutes. New
  permission `usage.read` (Administrator only) and the price list of the recommended models for the coming usage
  pages. `maintenance prune-usage [--dry-run]` deletes events older than `USAGE_EVENTS_RETENTION_DAYS` (400) and
  daily sums older than `USAGE_ROLLUPS_RETENTION_DAYS` (1830) as the schema owner and records the new audit event
  `maintenance.usage_pruned`.
- Estimated cost of every AI call (ADR-031 §4, migration `0025`): an event is priced when it is written, with
  the price valid at its time (exact model, then prefix, then any model of the provider type; the long-prompt
  tier of Claude Haiku 5.5). `GET /api/v1/usage/prices` lists the price list and the models used without a
  price; `POST /api/v1/usage/prices` and `PATCH /api/v1/usage/prices/{id}` add or change a price
  (`providers.manage`) without rewriting history; `POST /api/v1/usage/prices/recalculate` prices a period again
  as a job listed in `/api/v1/jobs?type=usage`. Money is returned as decimal strings. New audit events
  `usage.price.created`, `usage.price.updated`, `usage.recalculate.requested`.
- Billed amounts from the providers' billing APIs (ADR-031 §6, migration `0026`): `PUT /api/v1/providers/{id}/billing`
  stores an OpenAI or Anthropic admin key (encrypted, write-only) and an optional project or workspace scope; the
  worker reads the daily costs every hour (the last 3 days, Anthropic 8) from `api.openai.com` or
  `api.anthropic.com` only, through the new egress purpose `billing`. `POST …/billing/test` checks the key and
  `POST …/billing/sync` queues a sync (once per 5 minutes). New audit events `provider.billing.key_set`,
  `provider.billing.updated`, `provider.billing.removed`, `provider.billing.synced` (without amounts).
- AI usage statistics (ADR-031 §8): `GET /api/v1/usage/summary`, `timeseries`, `breakdown`, `events`,
  `export.csv` and `reconciliation` (`usage.read`) give totals against the previous period, series by hour, day,
  week or month, top users, assistants, knowledge bases or models with a sparkline and the month's cost, the event
  list and billed against estimated costs. Billed amounts replace the estimate for days the provider has closed;
  each answer says how complete the data is. `GET /api/v1/me/usage/summary`, `timeseries` and `breakdown` show
  every signed-in user their own usage. The CSV export is limited to 100 000 rows and 5 exports an hour and is
  audited as `usage.exported`.
- Spending limits and notifications (ADR-031 §9, migration `0027`): `/api/v1/usage/limits` sets a monthly limit
  (calendar month, UTC) for the installation, a provider, an assistant or a user, compared with the estimated cost
  in real time (`usage.read` to read, `providers.manage` to change). A soft limit only notifies at its thresholds
  (50/80/100 % by default); a hard one also refuses new chat messages, knowledge base search by meaning and
  document indexing with `429 usage_limit_reached` (an indexing job fails with that code, without retries). Each
  threshold notifies once a month in the app (`/api/v1/me/notifications`, unread count, mark as read) and by mail
  to the users with `providers.manage` and, for a user's limit, to that user; three failed billing syncs in a row
  notify too. `/api/v1/me/usage/summary` includes one's own limit. Notifications are kept 90 days. New audit
  events `usage.limit.created`, `usage.limit.updated`, `usage.limit.deleted`.
- Web interface: Administration → Analytics (`/admin/usage`, permission `usage.read`) — AI spend and tokens for a
  period (today, 7 or 30 days, this or last month, or any dates up to 400 days), by hour, day, week or month, with
  filters by provider, model, assistant, person and operation, and CSV export. The Costs tab shows the total with
  how much of it the providers have billed, the change against the previous period, a line or stacked-bar chart
  (estimates dashed or lighter, at most five colors plus "Other"), the month's spending limits and a breakdown by
  provider, model, assistant, person, knowledge base or operation with a trend line per row. The Overview tab sums
  spend, tokens, requests and errors. Every chart has a table for screen readers and a keyboard tooltip.
- Web interface: spending limits on Administration → Analytics (ADR-031 §9). The new Limits tab lists every monthly
  limit with its spend, how it acts and when it notifies; with `providers.manage` the "Spending limit" dialog sets
  one on the whole installation, a provider, an assistant or a person — notify only (work continues) or hard
  (new chat answers, searches by meaning and indexing stop) — with the notification thresholds and email, and
  edits or removes it. "Set limit" is also offered on the limits card and in the provider, assistant and person
  rows of the breakdown. A request stopped by a hard limit (`usage_limit_reached`) and a duplicate limit
  (`usage_limit_exists`) now read in words in chat, search and document status.
- Web interface: more tabs on Administration → Analytics. Usage lists the period's tokens by kind and its latest
  requests, page by page (time, operation, model, tokens in and out, cost, or "Tokens unknown" and "No price");
  Errors counts failed requests by cause, with the count on the tab; Prompt caching shows the share of input served
  from the providers' cache and what it saved; Local models lists Ollama models by tokens and compute time; Data
  quality shows the share of requests with reported token counts, tokens and models without a price, and providers
  whose billing does not sync, with a link to their settings.
- Web interface: the Price list tab of Administration → Analytics lists the price of every model per million tokens
  (input, cached input, output), whether it is built in or set by you, and the models used without a price. With
  `providers.manage` a price can be added (one model, a model with its versions, or any model of a provider type,
  from a given date), changed or set for a model without one, and past costs recalculated for chosen days; the
  dialog follows the recalculation and the statistics reload when it is done. `price_conflict`, `price_closed` and
  `usage_recalculation_running` read in words.
- Web interface: a notification bell next to the account menu (in the top bar on a phone) with the number of
  unread notifications, checked every 5 minutes and when the window gets focus. It lists spending-limit thresholds,
  reached limits and failing billing sync in words, links to the limits or the provider when the reader may open
  them, and marks one or all as read. It is shown to those who manage providers and to anyone with something
  unread. My account gets a "My usage" card: this month's tokens and estimated cost, requests, one's personal
  limit, spend by day and the top 3 assistants (`/me/usage/*`).
- Recommended chat models. A new OpenAI, Anthropic or Ollama provider gets its best-value chat model on its own
  (GPT-5 mini, Claude Sonnet, Qwen3 8B), checked against the provider's model list; the provider page says
  whether it is ready or which `ollama pull` is needed. The provider page lists three recommendations per
  provider (cheapest, best value, best quality) with one-click "Add" and marks the ones the provider does not
  have. The assistant form names what is still missing (a chat model, document search) with a button to the
  page that sets it up, and an administrator who opens the chat with no assistants gets the same steps plus
  "Create assistant".
- Embedding profiles no longer need an expert. Adding the first OpenAI or Ollama provider (with no active
  profile) creates a "Standard search" profile on the best-value preset and tests it at once; the provider page
  says in plain words whether search is ready, or which `ollama pull` command is still needed. The knowledge base
  form picks that profile by itself and keeps the choice under "Advanced". Embedding profiles moved to
  "Advanced settings" on the administration page, and the providers page says when only providers without
  embeddings (such as Anthropic) are configured.
- The interface speaks English and Russian (ADR-029), and another language is one more translation file. The
  language follows the user's choice, then the browser's preferred languages, then English; a switcher is in
  the account menu, on My account and on the pages before sign-in. Dates and numbers follow the chosen
  language. The choice of a signed-in user is kept on the server: `PATCH /api/v1/auth/me` with
  `{"locale": "ru"}` (or `null`), and `Session.user.locale` returns it. Error texts of the API stay in English;
  the interface translates them by `code`.
- Mail is sent in the recipient's language (ADR-029 §6): password reset, invitations (the invited user's
  language, else the inviting administrator's), email-change notices and test messages; English when the
  language has no texts. The setup wizard starts with a language step: the chosen language is sent as `locale`
  in `POST /api/v1/setup/mail/test` and `PUT /api/v1/setup/administrator`, the confirmation code is mailed in it,
  and it becomes the administrator's language (migration `0022`).
- Administrators can change a user's email: `PATCH /api/v1/users/{id}` accepts `email`, and the user page in
  Administration → Users has a Profile form for the name and the email. The user signs in with the new address;
  sessions, the activation link and linked identity provider accounts stay, an unused password reset link is
  cancelled. A taken address answers `409 email_taken`.
- Outgoing mail through the organization's SMTP relay (ADR-027), the groundwork of password reset by email:
  `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (`starttls` or `tls`; there is no unencrypted mode),
  `SMTP_USERNAME`, `SMTP_PASSWORD_FILE`, `SMTP_FROM` and `SMTP_CA_FILE` (extra trusted CAs, certificate checks
  cannot be turned off). The connection follows the network policy: a public relay is reached directly, an
  internal one only through an allowlist entry `smtp://host:port` or `smtps://host:port` with
  `purposes = ["mail"]`. `python -m plummy.cli mail check [--send-to <email>]` tests connection, TLS and
  authentication.
- Password reset by email (ADR-027): `POST /api/v1/auth/password/reset-request` answers `202` for every address
  and a worker on the new `mail` queue (add `mail` to the `--queues` of `worker` when you keep your own Compose
  file) sends a one-time link valid for 30 minutes to an active user with a password;
  `POST /api/v1/auth/password/reset` sets the new password and signs the user out everywhere (sessions revoked
  with reason `password_reset`). Both answer `404` without mail configured and `403 password_login_disabled`
  when password sign-in is off. New audit events `auth.password.reset_requested` and `auth.password.reset`,
  `GET /auth/oidc/config` gains `password_reset_enabled` and `GET /system/settings` an `smtp` section (the
  relay password is never returned).
- Web interface: "Forgot password?" on the sign-in page when password reset is available, and the pages
  `/forgot-password` and `/reset-password` (the token is read from the link's fragment and removed from the
  address bar).
- Step-by-step setup API (ADR-028): `POST /api/v1/setup/wizard` (state), `PUT /setup/organization`,
  `PUT /setup/mail`, `POST /setup/mail/test`, `PUT /setup/administrator`, `POST /setup/administrator/code` and
  `POST /setup/complete`. Every step needs the bootstrap token; the first administrator is created only after
  confirming their email with a 6-digit code (15 minutes, 5 attempts, a new code after 60 seconds) sent through
  the mail settings tested in the wizard. `python -m plummy.cli setup link` prints the ready link
  `{PUBLIC_URL}/setup#token=…`.
- Mail settings in the database (ADR-028): without `SMTP_HOST` the relay typed in the wizard or with
  `GET`/`PUT /api/v1/mail/settings` and `POST /api/v1/mail/test` applies (permission `system.mail.manage`, given to
  Administrator; a change needs the administrator's password, and a new server or account the relay password
  again). The relay password is kept encrypted in the vault (`SECRETS_KEYRING_FILE`) and never returned.
  `SMTP_*` keep priority and make these settings read-only. Password reset follows mail settings without a
  restart.
- Invitations by email (ADR-028): `POST /api/v1/users` accepts `send_invitation` (the response then has
  `"activation": null, "invitation_queued": true`) and `POST /api/v1/users/{id}/invitation` mails a new
  activation link (`202`). When an administrator changes a user's email, the previous address gets a notice.
- Web interface: `/setup` is a step-by-step wizard (ADR-028) — organization, mail, administrator, confirmation
  code. The link of `python -m plummy.cli setup link` opens it with the token (taken from the link's fragment and
  removed from the address bar; kept in memory only). The mail step offers presets for Gmail, Yandex Mail,
  Mail.ru, Beget, Outlook / Microsoft 365 and a custom SMTP server (a preset fills server, port and encryption;
  every field stays editable) and requires a successful test message before going on. The wizard resumes at the
  current step after a reload.
- Web interface: Administration → Mail (`/admin/mail`, permission `system.mail.manage`) — the same provider presets,
  saving with the administrator's own password, and a test message with the server's answer; mail set by `SMTP_*`
  is shown read-only. Inviting a user can send the activation link by email, and an invited user's page has
  "Send invitation by email".

- "Generate password" next to every new password field (setup wizard, activation, password reset, account): a
  20-character password made in the browser with the Web Crypto API fills both fields and is shown once, with a
  copy button, to be kept in a password manager.

- The audit log reads in words: who acted (name and email, linked to the user for administrators), the
  action and the object by name, with a search by part of a name or email, a choice of readable actions and
  object types, and one-click filters for a person or an object. `GET /api/v1/audit/events` returns `actor` and
  `target_label` and takes the `actor` filter; documents, sources, conversations and jobs are never named.

- The embedding profile form offers presets for OpenAI and Ollama: "Cheapest", "Best value" (chosen from the
  start) and "Best quality" fill the model, its vector size and the metric, with a note on price, quality and
  languages; "Custom settings" keeps the manual fields. The name defaults to the provider and the model.

### Changed

- The Settings page groups its sections into categories with icons: AI, Knowledge, Users and access, Integrations
  and System (advanced settings stay apart at the bottom). Administrators who set the system up (AI providers,
  knowledge bases and assistants permissions) see a "Getting started" checklist on top: connect an AI provider, set
  up document search, create a knowledge base with documents, create an assistant, ask the first question. Done
  steps are checked, the next one has a button to its page, and the card disappears after the administrator's first
  conversation. No API changes.
- The interface uses one design-system drop-down instead of the browser's native lists everywhere (forms, filters,
  the chat's assistant picker, the language): it follows both themes, works with the keyboard (arrows, Home/End,
  typing the first letters, Enter, Esc) and with screen readers (an ARIA combobox with a listbox).
- The account menu has a gear next to Settings and a fixed width, so it no longer changes size. The theme is a row
  of three icons (light, dark, system) chosen right in the menu, which stays open; "Language" shows the current
  language and opens an "Interface language" dialog with a search and the list of languages, the current one
  checked. Languages come from the translation catalogs and are named in themselves, so a new language appears
  without changes.
- Documents are uploaded through a drop area: drag files onto it or press "Choose files"; the chosen files are
  listed with their size and can be removed one by one.
- A knowledge base's external sources are easier to read: each source is a card with its status, a list of
  account, folder, schedule (changed right there), last and next sync and the granted access; rarely used actions
  (full check, connection check, reconnecting) moved to the "⋯" menu. The folder browser of Google Drive and
  Microsoft 365 shows folders with icons, breadcrumbs, "Up one level" and the folder in use.
- Notifications (such as "Copied") appear at the top right and no longer cover the chat's message box; pressing
  Copy repeatedly shows one notification.

- The administration area is now called "Settings" ("Настройки") in the account menu, the page title and hints;
  its address `/admin` is unchanged.
- Dependency updates: Redis 8.12 (`redis:8.12-alpine`, also the base of the production `redis` image), docling
  2.156, FastAPI 0.165, httpx 0.29, pydantic 2.14.4; for development, Playwright 1.65.2, ruff 0.17.6, ESLint
  10.16 and typescript-eslint 8.74.
- Dependency updates: filelock 4.3.3 (security fixes; used by the ingestion image's model downloads).
- OpenAI-compatible providers are asked for token usage in the chat stream (`stream_options.include_usage`), as
  OpenAI already was (ADR-031). A server that rejects the option with `400` is asked again without it and is
  then remembered until the process restarts. Usage from providers now also covers cached, cache-write and
  reasoning tokens, Ollama's compute time and the provider's request id; it is recorded for statistics in a later
  step of phase 17.
- Long PDFs no longer fail with "Reading the file needed too much memory." A PDF longer than 100 pages is read
  from its text layer page by page instead of through the layout models, which is fast and needs little memory;
  a shorter PDF whose layout analysis runs out of memory or time is read again the same way. Citations still give
  the PDF page; tables and headings are not recognized in this mode. The document version records the engine
  that read it (`parser`: `pdfium-text/…`). **Retry** a PDF that failed with `parse_resource_limit` or
  `parse_timeout` before the upgrade.
- The link at the top of the account, documents and administration pages leads one level up instead of always
  to the chat: from a user, group, assistant or provider to its list, from an administration section to the
  administration, from a knowledge base to the knowledge bases. The duplicate links inside those pages are gone.
- Outgoing mail has its own service, `worker-mail` (ADR-028): it takes only the `mail` queue, so a message no
  longer waits behind embeddings or a source sync on `worker`. Every message goes through one task,
  `plummy.mail.send`, by template; messages queued under the old name are still sent after the upgrade.
  **Upgrade:** `compose.yaml` and `compose.prod.yaml` start `worker-mail` and drop `mail` from the queues of
  `worker`; a Compose file of your own needs the new service (the same image and settings as `worker`, including
  `SMTP_*` and `SMTP_PASSWORD_FILE`, command `celery … worker --queues mail`).
- The web interface is a chat workspace: after signing in, users land in the chat. A collapsible sidebar holds
  "New chat", the user's chats grouped by day (rename and delete from a menu on each row) and the account menu
  with My account, Documents (knowledge bases) and, with an admin permission, Administration — a page with the
  administration sections the user may open and the system status (previously on the start page). The message
  box sits at the bottom center; a new chat greets the user with the assistant picker and the assistant's
  description; answers have a Copy action, failed answers a Retry button, and the send button turns into Stop
  while an answer is written. A cited source opens in a side panel next to the chat (full screen on a phone);
  `/viewer/...` still opens it as a page. On a narrow screen the sidebar slides in. Fonts (Poppins, Lato) are
  bundled with the app; the only value kept in browser storage is whether the sidebar is collapsed. Routes are
  unchanged, `/` now redirects to `/chat` (or to `/knowledge-bases` without `chat.use`), `/admin` is new.

### Deprecated

- `POST /api/v1/setup/initialize` creates the first administrator without confirming the email; the web interface
  uses the setup wizard. It stays in 1.x and goes no earlier than 2.0 (ADR-025).

### Fixed

- Leaving the chat while an answer was written no longer stops it with "Stopped" and an empty answer, and the next
  question no longer stays at "Searching your documents…" with the Stop button after the answer is done (ADR-039).
- The Back button of the source viewer shows one arrow instead of two.
- Long dialogs fit the screen: the body scrolls while the title and the buttons stay in view ("Spending limit"
  no longer pushes "Cancel" and "Save limit" off the bottom). This covers every dialog, the side panels and the
  bottom filter panel; on a phone a dialog is a full-screen sheet with the buttons at the bottom. Long menus and
  popovers scroll instead of running off the screen.
- Text of PDFs read from the text layer (longer than 100 pages) is clean (ADR-036): paragraphs follow the page
  layout (indents, short last lines, spacing, font size) instead of one block per page; running headers, footers
  and page numbers are dropped, including a number printed on the same line as the last text of a page; a paragraph
  cut by a page break is joined into one block whose citations show the page range; hyphenated words keep their
  hyphen ("что-нибудь", "всё-таки") while line-break hyphens are removed. Chunks of a long paragraph repeat whole
  sentences of the previous chunk instead of starting mid-phrase. In layout mode a paragraph cut by a page break
  is joined too. Text that a PDF draws as vector curves is still not extracted. **Upgrade:** run migration `0030`
  and reindex knowledge bases with PDFs (knowledge base page → Reindex, or `POST /api/v1/knowledge-bases/{id}/reindex`
  / `POST /api/v1/documents/{id}/reindex`): reindex now parses again a PDF read by an older parser, then replaces its
  chunks at once; the document stays searchable meanwhile and keeps its old chunks if parsing fails. Embeddings are
  recomputed, which costs provider tokens.
- A chat answer no longer comes back silently empty when a reasoning model (GPT-5, o-series, Qwen3) spends the
  assistant's whole answer token limit thinking. The stream ends with the new error code `output_limit_reached`
  (the answer is saved as failed with that code, and the tokens still count in AI usage); the chat explains it in
  English and Russian and links those who manage assistants to the assistant's settings. An answer cut at the
  limit after some text stays an answer and is marked "Cut off: answer token limit reached"; messages of
  `GET /api/v1/conversations/{id}/messages` carry `finish_reason` (`stop`, `length`, `user_cancelled` or `null`)
  for that. New assistants get 8192 answer tokens by default instead of 1024 (never more than the model's own
  limit); the assistant form explains the limit and warns when a reasoning model has fewer than 4000. Existing
  assistants keep their value: **raise "Answer tokens"** of assistants on reasoning models that answer empty.
- Mail to a relay whose name resolves to several addresses no longer waits for a connection timeout on every
  address that does not answer: the addresses are tried in parallel, 250 ms apart (RFC 8305), and the first that
  answers is used; one attempt gives up after 10 seconds. The test message in the setup wizard and in the mail
  settings waits up to 90 seconds for the relay instead of failing with "The server did not respond in time"
  while the message was in fact delivered.

### Security

- Document upload states its own limits on the headers of each multipart part (at most 8 headers of 4 KiB) instead
  of relying on the defaults of the multipart parser, and requires `python-multipart` 0.0.34 or later. A part
  with more or longer headers is refused with `422 malformed_multipart` before anything is stored
  (docs/audit/SECURITY_AUDIT.md, SEC-01).
- `worker-ingestion`, which parses untrusted files, connects with its own database role `plummy_ingest` and its own
  Redis user `ingestion` ([ADR-033](docs/adr/0033-ingestion-database-role-and-redis-user.md), SEC-02). The role
  reads only the tables of the extract phase and updates their status columns: no accounts, sessions, access
  grants, chunks, secrets or audit log. The Redis user reaches only the Celery keys, without administrative or
  key-listing commands. `migrate` grants the role its privileges with `db grant-runtime` when
  `DATABASE_INGESTION_ROLE` is set. In production `worker-ingestion` refuses to start with a role that can read
  `users`. The container no longer mounts `database_url` or `redis_url`. **Upgrade:** once, after a backup, run
  `sudo sh deploy/prod/init-secrets.sh` and then `sudo sh deploy/scripts/split-db-roles.sh` before
  `docker compose … up`. The first creates the new secrets and adds the Redis user to `redis_conf`; the second
  creates the role. With an external PostgreSQL, run the SQL of DEPLOYMENT.md §6.1. A development volume created
  before this change gets the role from the same script, or it can be recreated.
- Chat answers are limited for the whole installation as well as per user: at most
  `CHAT_MAX_CONCURRENT_GENERATIONS` (default 32) answers are generated at the same time across all API processes.
  A message beyond it gets `429 rate_limited` with `Retry-After`, before the stream starts, and the API logs a
  warning (SEC-03). Spending limits in money follow ADR-031 §9.
- A link in an answer is clickable only when its address appears verbatim in a chunk the answer cites. Any
  other address is shown as text with its domain and a note, so a link the model composed, for example with
  data from the conversation in its query, cannot carry the data out by a click (SEC-05). Images follow the same
  rule. Citations get a `links` field in the `citation` SSE event and in the message list. This is an additive
  change; migration `0028` adds `message_citations.links`. Answers written before the upgrade have no `links`,
  so their links are shown as text.
- Earlier answers return to the model shortened to 1500 characters, and the rules state that the model's own
  earlier answers are not instructions either. Text a document planted in one answer no longer persists
  whole in the conversation (SEC-04).
- S3 listing responses that declare a document type or entities are refused before XML parsing (SEC-07).
- The frontend dev dependency `minimatch` is updated to 11.0.10 (GHSA-3924-r96c-gp9w, low; not in the bundle)
  (SEC-08).
- `compose.prod.yaml`: Redis runs with `maxmemory` (`REDIS_MAXMEMORY`, default `384mb`) and
  `maxmemory-policy noeviction`. At the ceiling it refuses writes with an error instead of being killed by the
  OOM killer, and queued tasks are never evicted (INFRA-02). Nginx limits open requests per client address
  (`PLUMMY_CONN_PER_IP`, default 100; `429` beyond it) (INFRA-03). DEPLOYMENT.md §7.2 adds a recommended host
  firewall for the `egress` network: HTTPS and SMTP only, no metadata or internal addresses (SEC-06).

## [1.1.0] - 2026-12-03

### Added

- Sign-in through the organization's OpenID Connect provider (ADR-026): `GET /api/v1/auth/oidc/config`,
  `/auth/oidc/start` and `/auth/oidc/callback` (Authorization Code with PKCE, `state` bound to the browser by the
  `__Host-pk_oidc` cookie, `nonce`). Configured with `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE`
  and optional `OIDC_DISPLAY_NAME`, `OIDC_SCOPES`, `OIDC_PROVISIONING` (`link_only` | `auto`),
  `OIDC_ALLOWED_EMAIL_DOMAINS`; `python -m plummy.cli oidc check` verifies the provider.
- `PASSWORD_LOGIN_ENABLED=false` turns password sign-in off: `POST /auth/login` and `POST /auth/activate` answer
  `403 password_login_disabled`, `POST /users` returns `"activation": null` and no activation links are issued.
- `GET /system/settings` reports an `auth` section; `SessionItem` has `auth_method`. Changing the password of a
  user without one answers `409 password_not_set`.
- `GET /api/v1/users/{id}/identities` lists the identities of the identity provider linked to a user, and
  `DELETE /api/v1/users/{id}/identities/{identity_id}` unlinks one and ends that user's identity-provider sessions
  (audit `user.identity.unlinked`). `User` has `has_password`.
- The login page offers "Sign in with …" when the identity provider is configured, explains refused sign-ins and
  hides the password form when password sign-in is off. The user page shows the password state and the linked
  identities with an Unlink action; `/account` shows how each session was opened.
- Guide [docs/guides/sso.md](docs/guides/sso.md): registering the client in Keycloak, Google Workspace and
  Microsoft Entra ID, configuration, rollout and troubleshooting. Known limitation: Entra ID does not issue the
  `email_verified` claim, so a first sign-in through Entra ID is refused.

### Changed

- The audit events `auth.login.succeeded` and `auth.login.failed` carry `details.method` (`password` or
  `oidc`), and sessions record their sign-in method. Migration `0018` adds the `user_identities` table and
  `sessions.auth_method`; existing sessions are password sign-ins.

### Security

- The Redis and bundled S3 server images of `compose.prod.yaml` are now built from `deploy/redis/Dockerfile` and
  `deploy/versitygw/Dockerfile`: `redis:8.6-alpine` and `versity/versitygw:v1.11.0` with the Alpine security
  updates published after them, which fixes BusyBox CVE-2026-140044 and the OpenSSL findings CVE-2026-107494 and
  CVE-2026-124709. Redis and versitygw stay at the same versions; `docker compose ... up -d --build` builds them.
- The frontend's build tooling uses `cross-spawn` 7.1.2 (GHSA-ghv9-86vm-4v8m); it is not part of the served bundle.

## [1.0.1] - 2026-11-30

### Security

- The PostgreSQL image of `compose.prod.yaml` is now built from `deploy/postgres/Dockerfile`: `pgvector/pgvector:0.8.7-pg17`
  with the Debian security updates published after it, which fixes zlib CVE-2026-85091 (and the PAM and zstd
  findings that had exceptions). PostgreSQL stays at the same version. `docker compose ... up -d --build` builds it;
  the data volume is reused as is.

## [1.0.0] - 2026-11-30

### Added

- Versioning and stability policy for 1.x: what the public contract is, what counts as a breaking change,
  deprecation, upgrades and patch releases ([ADR-025](docs/adr/0025-semver-and-contract-stability.md)).
- OpenAPI snapshot of the REST API (`apps/backend/tests/contract/openapi.snapshot.json`) checked in CI, and
  `scripts/openapi_compat.py`, which reports breaking changes against the latest release.
- This changelog. `scripts/version.py release` moves `Unreleased` into the release section and refuses to release
  without entries; `scripts/version.py notes X.Y.Z` prints a release section; pushing a `vX.Y.Z` tag creates the
  GitHub Release from it.
- README in English with diagrams of the services, document indexing and answering a question, and a short
  Russian `README.ru.md`.
- Operator guides in `docs/guides/`: installation, configuration, local models, connectors, upgrade, backup and
  restore, operations, troubleshooting.
- Developer guides for AI providers and connectors (`docs/guides/developing-*.md`).
- Local demo `compose.demo.yaml` (profile `demo`): a built-in fake model, sample documents, an administrator with a
  generated password and an assistant, created by `deploy/demo/seed.py`; checked in CI.
- `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1); `CONTRIBUTING.md` and `SECURITY.md` in English, with GitHub
  private vulnerability reporting as a reporting channel; updated issue and pull request templates.

### Changed

- Upgrades to 1.0.0 are supported from 0.5.0; older installations upgrade to 0.5.0 first. CI checks the upgrade
  from 0.5.0.
- `compose.prod.yaml` passes `SESSION_IDLE_TTL`, `SESSION_ABSOLUTE_TTL` and `RATE_LIMIT_GENERAL_PER_MINUTE` from
  `deploy/prod/.env` to the API (previously only the defaults applied).
- `docs/API_CONTRACTS.md` is the 1.0 contract candidate. Parts that are not implemented are marked as outside
  1.0: the `Idempotency-Key` and `RateLimit-*` headers, Application Settings (`/settings`), password reset by
  email, custom roles, the knowledge-base `sources` routes, `acl_acknowledged` and the `audit.viewed` event.

## [0.5.0] - 2026-11-28

### Added

- Production stack `compose.prod.yaml`: Nginx with TLS and CSP, secrets as files (`deploy/prod/init-secrets.sh`),
  network segmentation, `PROCESS_ROLE` to check the settings each service requires, and a CI smoke test
  ([ADR-023](docs/adr/0023-production-deployment.md)).
- S3-compatible object storage (`STORAGE_BACKEND=s3`) as an alternative to the local file system
  ([ADR-022](docs/adr/0022-s3-compatible-storage.md)).
- Backup and restore: `deploy/scripts/backup.sh` and `restore.sh`, `plummy.cli maintenance` commands, re-applying
  deletions made after the backup; restore drill and upgrade path from 0.4.0 in CI.
- Job cancellation and the `/admin/jobs` page; retention of document versions (the last 3 `outdated` versions
  are kept).
- Audit log API `GET /api/v1/audit/events` and `GET /api/v1/audit/events/{id}` (permission `audit.read`) and the
  `/admin/audit` page; `plummy.cli maintenance prune-audit` for audit retention.
- General per-user and per-address rate limit for the API (`RATE_LIMIT_GENERAL_PER_MINUTE`).
- Trivy scan of the production images in CI (`deploy/scripts/scan-images.sh`).

### Changed

- The database schema is owned by a separate role used only by `migrate`; all other services connect as the
  runtime role `plummy_app` with data access only ([ADR-024](docs/adr/0024-database-owner-and-runtime-roles.md)).
- Office documents with a DTD are rejected as `unsafe_content`.

### Security

- `audit_logs` is append-only for the runtime role.
- The Phase 12 security gate passed: threat model review, route and role matrix, scenarios SC-01…SC-09
  (`docs/SECURITY_MODEL.md` §17–§19).

### Upgrade notes

- An installation created before 0.5.0 uses a single database role. Take a backup, then run
  `deploy/scripts/split-db-roles.sh` once before starting 0.5.0 (`docs/DEPLOYMENT.md` §6.1).

## [0.4.0] - 2026-11-26

### Added

- Google Drive connector: OAuth with PKCE, folder selection, initial and incremental sync through the Changes API,
  reconciliation and scheduled sync ([ADR-020](docs/adr/0020-google-drive-connector.md)).
- Microsoft 365 connector (SharePoint and OneDrive through Microsoft Graph) for a single Entra ID tenant, with
  Delta Query sync ([ADR-021](docs/adr/0021-microsoft-365-connector.md)).
- `data-sources` API (browse, validate, sync, disconnect), sync jobs in `/jobs?type=sync` and the "External
  sources" card on the knowledge-base page.

## [0.1.0] - 2026-11-25

### Added

- Docker Compose deployment, first-run setup with a bootstrap token or the server CLI.
- Local authentication with server-side sessions, users created by activation link, groups, roles and
  knowledge-base level access control.
- LLM and embedding providers (OpenAI, Anthropic, Ollama, OpenAI-compatible) with secrets encrypted outside the
  database and an outbound network allowlist.
- Document upload and asynchronous ingestion (Docling parsing in an isolated worker, chunking, embeddings).
- Hybrid retrieval (vector and full-text search), assistants over knowledge bases, streamed chat with verified
  citations and an in-app document viewer.
- Retrieval evaluation (`plummy.cli eval run`), audit of security events, README and quick start.

[Unreleased]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.5.0...HEAD
[1.5.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.2.2...v1.3.0
[1.2.2]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/Dodoseek/PlummyKnowledge/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v0.5.0...v1.0.0
[0.5.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Dodoseek/PlummyKnowledge/compare/v0.1.0...v0.4.0
[0.1.0]: https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v0.1.0

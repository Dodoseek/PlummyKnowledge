# PlummyKnowledge — Development Roadmap

| | |
|---|---|
| Статус | v0.1 |
| Источник | [PROJECT_BLUEPRINT.md](PROJECT_BLUEPRINT.md) §13, §19, §21, §22 |
| Решения | [ADR-001…019](adr/README.md) |
| Связанные документы | [PRODUCT_SPEC.md](PRODUCT_SPEC.md), [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY_MODEL.md](SECURITY_MODEL.md) |

Последовательность фаз 0–13 взята из blueprint без изменений. Документ добавляет к каждой фазе решения ADR-005…008,
security gate (проверки безопасности **внутри** фазы) и критерии выхода. Фаза 12 — это итоговый аудит и hardening,
а не первая проверка безопасности.

## 1. Принципы последовательности

1. Сначала работающий end-to-end сценарий, затем расширение (§22 п.1). Ядро: Docker Compose → login → provider config →
   upload PDF → parse → chunk → embed → retrieve → streamed answer → verified citation (§22).
2. Bootstrap и авторизация готовы **до** полноценного пользовательского сценария (Фазы 2–3).
3. Локальная загрузка — **первый** источник документов (Фаза 5).
4. Единый ingestion pipeline ([ADR-008](adr/0008-unified-document-ingestion.md)) появляется **до** Google Drive и
   Microsoft 365 (Фаза 5 < Фазы 9–10).
5. Полноценный RAG работает **до** сложных внешних интеграций (Фазы 6–8 < Фазы 9–10).
6. Безопасность проверяется на протяжении всей разработки: каждая фаза закрывается своим security gate.
7. Не начинать Google OAuth, Microsoft Graph и сложный RAG до стабильного запуска каркаса (§21).
8. Каждая фаза соответствует Definition of Done (§12, [../CLAUDE.md](../CLAUDE.md)).

## 2. Фазы

### Фаза 0 — Product discovery (§13)

- Vision, target users, MVP/out-of-scope — [PRODUCT_SPEC.md](PRODUCT_SPEC.md).
- Repository, README, roadmap, ADR index — [adr/README.md](adr/README.md).
- User journeys и threat model — [SECURITY_MODEL.md](SECURITY_MODEL.md).
- **Выход:** спецификации согласованы, ADR-001…008 Accepted. *(Текущее состояние: документация готова; README,
  NOTICE и GitHub Project — первая рабочая сессия §21.)*

### Фаза 1 — Repository и developer experience (§13)

- Monorepo и lockfiles; Dockerfiles и Compose: PostgreSQL+pgvector, Redis, backend, worker, frontend.
- Healthchecks, Pydantic Settings (основа Instance Settings, ADR-006), Alembic, `.env.example` без секретов.
- Ruff, pytest, mypy/pyright; ESLint, Prettier, strict TypeScript, Vitest.
- GitHub Actions, pre-commit, issue/PR templates; проверка `scripts/version.py check` в CI; версия приложений из
  `VERSION` ([ADR-009](adr/0009-automatic-versioning.md)).
- **Security gate:** нет секретов в репозитории и `.env.example`; ошибки конфигурации останавливают старт; порты
  БД/Redis не публикуются наружу; dependency scanning в CI (раннее включение пункта Фазы 12).
- **Выход:** `docker compose up` поднимает сервисы, health/readiness зелёные, CI проходит.
- *(Текущее состояние: фаза выполнена. Сессии 2–5: backend, frontend, PostgreSQL+pgvector, Redis, Alembic, Compose,
  Ruff/mypy/pytest, ESLint/Prettier/Vitest, версия из `VERSION`, Celery worker с задачей `plummy.system.ping`
  (retry с backoff, журнал жизненного цикла без payload, `plummy.cli worker check`). GitHub Actions
  (`.github/workflows/ci.yml`): тесты на Compose-стеке, ruff, mypy, frontend-проверки, `version.py check`, secret
  scan, `pip-audit`, `npm audit`, dependency review в PR; Dependabot; pre-commit в `.githooks` (secret scan и lint
  staged-файлов); шаблоны issue/PR. Сознательно отложено: Celery beat и разделение очередей — с первыми задачами
  ingestion (Фаза 5).)*

### Фаза 2 — Core backend и data model (§13)

- Async SQLAlchemy session lifecycle и transaction boundaries.
- User, Group, Role, Permission и связи; системные роли и permissions — миграцией. Сущности Organization нет:
  инсталляция принадлежит одной организации ([ADR-012](adr/0012-single-organization-deployment.md)).
- `instance_state` и CLI `python -m plummy.cli admin create` — серверный способ создать первого администратора
  (ADR-006); остаётся процедурой восстановления.
- Query patterns с фильтрами доступа, audit events, migrations.
- **Предварительно:** ADR-012 (Accepted).
- **Security gate:** тесты «чужие данные недоступны» для первых ресурсов; SC-05 — с появлением документов (Фаза 5).
- **Выход:** модели и миграции проверены на чистой БД и upgrade path.
- *(Текущее состояние: **фаза завершена.** Этапы «Bootstrap & Authentication» и «Users & RBAC» реализовали
  `users`, `user_activation_tokens`, `groups`, `user_groups`, `roles`, `permissions`, `role_permissions`,
  `user_roles`, `group_roles`, `sessions`, `instance_state`, `audit_logs` (миграции `0002`–`0006`, проверены на
  чистой БД и upgrade/downgrade), UnitOfWork, CLI, cursor-пагинацию ([ADR-014](adr/0014-list-pagination.md)) и
  тесты «чужие данные недоступны» для сессий пользователей.)*

### Фаза 3 — Authentication/authorization и bootstrap (§13, ADR-006)

- Password hashing (Argon2id), login/logout, серверные сессии с отзывом и сроками, rate limiting
  ([ADR-013](adr/0013-auth-session-strategy.md)); управление своими сессиями и смена пароля.
- Permission policy service и проверки в use cases; CSRF/cookie strategy.
- Группа `setup`: bootstrap token, `GET /setup/status`, `POST /setup/initialize`, режим `cli_only`.
- Instance Settings только на чтение (`GET /system/settings`).
- Управление пользователями, группами и ролями; создание пользователей ссылкой активации
  ([ADR-015](adr/0015-user-activation-links.md)); защита последнего администратора.
- **Предварительно:** ADR-013 (Accepted).
- **Security gate:** negative RBAC tests; revoked sessions отклоняются; SC-03, SC-04; тела setup-запросов не
  логируются.
- **Выход:** первый администратор создаётся только с bootstrap token или CLI; защищённый endpoint работает.
- *(Текущее состояние: **фаза завершена.** Реализованы bootstrap token и CLI (`setup init-token`, `admin create`,
  `admin reset-password`), `GET /setup/status`, `POST /setup/initialize`, режим `cli_only`, login/logout/me,
  сессии, CSRF, лимиты входа, `SecurityContext.require`, `require_permission`; свои сессии
  (`GET/DELETE /auth/sessions`), смена пароля, активация (`POST /auth/activate`), `GET /system/settings`;
  API пользователей, групп и ролей (эффективные права = прямые роли ∪ роли групп); frontend: setup, login, guards,
  `/account`, `/activate`, `/admin/users`, `/admin/groups`. Тесты: SC-03, SC-04, revoked sessions, negative RBAC,
  последний администратор (в том числе параллельно), одноразовость активации.
  **Перенесено:** Application Settings (`GET/PATCH /settings`) и SC-02 в части Application Settings — вместе с
  первыми настройками, которые в них появятся (лимиты чата, retention), не позднее Фазы 7; сброс пароля по email —
  с появлением email-инфраструктуры.)*

### Фаза 4 — AI provider abstraction и сетевая политика (§13, ADR-007)

- `LLMProvider`, `EmbeddingProvider`, capabilities, typed errors.
- **`SafeHttpClient`** и network allowlist в Instance Settings — до первого адаптера.
- Адаптеры OpenAI, Anthropic, Ollama, OpenAI-compatible — через одни и те же интерфейсы.
- Connection tests, encrypted secrets, timeout/retry/cancellation; contract tests.
- **Предварительно:** ADR «Шифрование секретов» — [ADR-016](adr/0016-secret-encryption.md) (Accepted).
- **Security gate:** SSRF-тесты по каждому классу адресов и альтернативным записям IP; SC-02 (`endpoint_not_allowed`),
  SC-06, SC-07; секреты не возвращаются и не логируются.
- **Выход:** облачный и локальный (Ollama через allowlist) провайдеры проходят connection test и contract tests.
- *(Текущее состояние: **фаза реализована.** Секреты: AES-256-GCM, key ring вне БД (`SECRETS_KEYRING_FILE`), CLI
  `secrets init-keyring | generate-key | status | rotate`, проверка readiness ([ADR-016](adr/0016-secret-encryption.md),
  миграция `0007`). Сеть: `[[network.allowlist]]` в `CONFIG_FILE`, `SafeHttpClient` с pinning проверенного IP,
  audit `network.egress.denied`. Порты `LLMProvider`/`EmbeddingProvider` с typed errors, capabilities,
  retry/timeout/cancellation; адаптеры OpenAI, Anthropic, Ollama, OpenAI-compatible на `httpx` без SDK. API
  `providers`, моделей и `embedding-profiles` (миграция `0008`), connection test с лимитом `provider_test`;
  frontend `/admin/providers`, `/admin/providers/:id`, `/admin/embedding-profiles`. Тесты: SSRF по классам адресов и
  записям IP, SC-02, SC-06, SC-07, секреты не возвращаются; contract tests адаптеров — против локальных
  fake-серверов. Живые проверки с реальными провайдерами и Ollama — `LIVE_PROVIDER_TESTS=1` с ключами, в CI не
  запускаются.)*

### Фаза 5 — Local document ingestion (§13, ADR-008)

- `StorageProvider` и local storage; quarantine upload.
- Document Source `upload` (создаётся с KB); `Document`/`DocumentVersion`; file validation.
- `ParserProvider` + Docling, normalized document structure.
- `ChunkingStrategy`, Celery tasks, idempotency/retry; embeddings, pgvector, job status, reindex/delete.
- Все 12 стадий единого pipeline; стадии 1–2 сразу спроектированы под коннекторы.
- Tests PDF/DOCX/XLSX/TXT/CSV/MD.
- **Предварительно:** ADR «Хранение векторов».
- **Security gate:** лимиты размера/страниц/распаковки, archive bombs, malicious filenames, изоляция парсера; SC-05
  для документов; SC-09; deleted docs не находятся.
- **Выход:** загруженный PDF/DOCX проходит pipeline до `ready`; повторы не создают дубликатов.
- *(Текущее состояние: **фаза реализована** (5.0–5.7). Хранение векторов — [ADR-017](adr/0017-vector-storage.md);
  миграции `0009` (KB, источники, документы, версии, chunks, embeddings, `ingestion_jobs`) и `0010`. Local storage с
  областями `quarantine`/`documents`, ключи генерирует сервер. Upload с потоковой проверкой размера и rate limit;
  стадии 2–7 — в `worker-ingestion` (отдельный образ с Docling, без сети и секретов, parser в дочернем процессе с
  timeout/rlimits), стадии 8–12 — в `worker` (structure-aware chunking 512/64, embeddings через `EmbeddingProvider`,
  атомарное переключение версии). API KB (list/create/get), documents (list/upload/get/versions/delete/reindex),
  jobs (list/get/retry); purge сразу после удаления; Celery beat `scheduler` (cleanup quarantine, requeue,
  purge sweep). Frontend `/knowledge-bases`, `/knowledge-bases/:id`. Parsing проверен с реальным Docling
  (`tests/ingestion`, образ `worker-ingestion`), стадии 8–12 — integration-тестами на PostgreSQL с fake embedder;
  прогон до `ready` с реальным embedding-провайдером не выполнен. Не реализовано в фазе: `Idempotency-Key` upload, новые версии существующего
  документа через upload, лимит объёма загрузок в час, cancel jobs, API chunking settings, grace period purge.)*

### Фаза 6 — Retrieval и RAG evaluation (§13)

- Vector search и PostgreSQL full-text search; hybrid fusion (RRF); KB/source/version filters; deduplication.
- Bounded context assembly и citation ID validation.
- Evaluation dataset (30–50 документов, 50–100 вопросов) и метрики Recall@K/citation precision.
- Prompt injection test cases.
- **Предварительно:** ADR «FTS-конфигурация».
- **Security gate:** unauthorized chunks не попадают в LLM; выдуманные citation IDs отклоняются; SC-08.
- **Выход:** метрики evaluation зафиксированы как baseline.
- *(Текущее состояние: **фаза реализована** (6.0–6.6). FTS — [ADR-018](adr/0018-full-text-search-configuration.md)
  (поправка §3 по итогам baseline, утверждена: совпадение по любому слову, `ts_rank`), миграции `0011`/`0012`. Hybrid
  retrieval (`RetrieveChunks`): авторизация KB до embedding, фильтры §5.11 в SQL обеих веток, RRF, dedup, бюджет;
  context assembly и citation IDs `c1…cn` с потоковой валидацией; SC-08 — детерминированные тесты prompt layout.
  `POST /knowledge-bases/{id}/search` и поиск на странице KB. Evaluation: набор `synthetic-v1` (36 документов,
  87 вопросов), Recall@K/MRR/nDCG, `python -m plummy.cli eval run`; baseline на `bge-m3` (Ollama) —
  [docs/evaluation/baseline-2026-11.md](evaluation/baseline-2026-11.md): vector R@10 0,99 / MRR 0,89, hybrid
  R@10 0,99 / MRR 0,81, keyword R@10 0,94 / MRR 0,70. **Отклонения от плана:** citation precision и прочие
  метрики генерации перенесены в harness Фазы 8 (нужны ответы LLM); равновесный RRF уступал vector в top-1 —
  после перебора fusion взвешена (vector 1,0, keyword 0,1): hybrid R@1 0,82 / MRR 0,90, на уровне vector; rate limit поиска — новый профиль `search`
  (30/мин на пользователя, утверждён 2026-11-25).)*

### Фаза 7 — Knowledge Bases и Assistants (§13, ADR-005)

- CRUD KB, sources, KB-level access.
- CRUD Assistant, instructions, model/retrieval profiles.
- Assistant Access Model: доступ ко всем KB ассистента; ассистент без KB — только `assistants.manage`.
- Проверки доступа и тесты комбинаций permissions.
- **Security gate:** SC-01; отзыв доступа к KB (прямого и через группу) немедленно скрывает ассистента.
- **Выход:** матрица комбинаций «пользователь × KB × ассистент» покрыта тестами.
- *(Текущее состояние: **фаза реализована** (7.1–7.5). Управление KB: `PATCH` (имя, описание; смена embedding
  profile → `422 embedding_profile_change_not_supported`), `DELETE` с purge (только `knowledge_bases.manage`),
  `GET`/`PUT /access` с audit и защитой от потери собственного `manage`, `POST /reindex`. Миграция `0013`
  (`assistants`, `assistant_knowledge_bases`); ассистенты: домен, политика доступа ADR-005 (`application/assistants/
  access.py`; список для чата фильтруется в SQL, карточка — через политику), CRUD `/assistants` с `availability`;
  все KB ассистента используют его embedding profile. Frontend: настройки и доступ на странице KB,
  `/admin/assistants`, `/assistants` (без чата). Security gate: `tests/integration/test_assistant_access.py` —
  матрица (прямой доступ, группа, оба пути, `knowledge_bases.manage`, без доступа, без `chat.use`, ассистент без KB,
  `disabled`), SC-01, немедленный отзыв (прямой grant, grant группы, выход из группы, удаление группы, снятие роли,
  удаление KB, отключение ассистента); каждый тест сверяет список с карточками. **Отложено:** предупреждение о
  пользователях, теряющих доступ при добавлении KB, `acl_acknowledged`, смена profile у KB, `Idempotency-Key`.)*

### Фаза 8 — Chat UI и streaming (§13)

- Login/setup/chat/history UI; setup wizard (ADR-006).
- SSE client и typed events, stop generation.
- Citation display и protected in-app viewer.
- Loading/error/empty states, accessibility, E2E.
- **Предварительно:** ADR «Генерация в API или worker» — [ADR-019](adr/0019-answer-generation-in-api-process.md)
  (генерация в процессе API).
- **Security gate:** XSS-тесты рендеринга ответа (Markdown без сырого HTML, без автозагрузки внешних изображений);
  CSRF; viewer повторно проверяет доступ; E2E для SC-01.
- **Выход:** вертикальный сценарий §22 работает end-to-end → **релиз 0.1.0** (вместе с минимальным open-source
  пакетом, см. §3).
- *(Текущее состояние: **фаза реализована** (8.0–8.7); релиз **0.1.0** (тег `v0.1.0`) выпущен по решению владельца вместе с
  минимальным open-source пакетом: README с quick start, LICENSE, NOTICE, CONTRIBUTING, SECURITY. ADR-019: генерация в
  процессе API, Redis-семафор (2 генерации на пользователя), stop-флаг, жёсткий таймаут, heartbeat, разрыв
  соединения сохраняет ответ как `stopped`; миграция `0014` (диалоги, сообщения, цитаты, generation runs).
  API: `/conversations` (список, карточка, история, rename, delete с purge), `POST /chat/stream` (SSE, ADR-005 на
  каждом сообщении, потоковый фильтр citation IDs), `POST /chat/runs/{id}/stop`, viewer
  `GET /documents/{id}/versions/{vid}/chunks/{cid}/view` (±2 фрагмента, повторная проверка доступа), sweep
  зависших ответов в `scheduler`. Frontend: `/chat` (fetch + `ReadableStream`, Stop, карточки цитат, история),
  `/viewer`, ссылка «Chat», «Start chat» на странице ассистентов; Markdown ответа без сырого HTML и без загрузки
  изображений. E2E: `apps/e2e` (Playwright) на `compose.e2e.yaml` с фейковым OpenAI-compatible провайдером,
  job CI «E2E». Security gate: XSS — Vitest `AnswerMarkdown.test.tsx`/`viewer.test.tsx`; CSRF/Origin, `no-store`,
  отсутствие текста диалога в логах — `test_chat_security_gate.py`; viewer — `test_source_viewer.py`; SC-01 из
  браузера — `apps/e2e/tests/access.spec.ts`. **Отложено:** метрики качества генерации (citation precision,
  groundedness) — нужен отдельный harness с настоящей моделью; `Idempotency-Key`; audit `document.viewed` и
  отдельный rate limit viewer; формальный аудит accessibility; CSP и Nginx — Фаза 11. Snippet цитаты и имя
  удалённого ассистента остаются в истории диалога после потери доступа (сам фрагмент открывается только при
  доступе).)*

### Фаза 9 — Google Drive (§13)

- Scopes и verification requirements; OAuth state validation, encrypted refresh tokens, folder picker.
- Recursive listing, download/export, initial sync; Changes API cursor, incremental sync, rename/move/delete.
- Throttle/backoff, revoke, reconciliation, tests и docs.
- Коннектор только реализует `DataSourceConnector`; документы идут в общий pipeline (ADR-008).
- Решения — [ADR-020](adr/0020-google-drive-connector.md). Шаги: 9.0 ADR и спецификации; 9.1 схема (`0015`), домен,
  redirects в `SafeHttpClient`; 9.2 OAuth и API `data-sources`; 9.3 адаптер Google Drive; 9.4 синхронизация и
  расписание (`0016`, `POST /data-sources/{id}/sync`, очередь `connectors`); 9.5 UI, E2E и security gate. Выполнены
  9.0–9.5.
- **Security gate:** OAuth state/PKCE; честное отображение scopes; redirects загрузки проверяются `SafeHttpClient`;
  SC-08 на внешних документах; удаление в источнике отражается в индексе.
  *(Выполнено: state/PKCE, сверка сессии и одноразовость — `test_data_sources_api.py`, фейковый Google проверяет
  client secret, redirect URI и PKCE; фактические scopes и предупреждение — UI и `sources.test.tsx`; redirects
  загрузки — `test_safe_http_redirects.py`, `test_google_drive.py`; SC-08 на документе из Drive (враждебные имя и текст остаются
  экранированными данными, невыданные citation IDs отклоняются) — `test_source_sync.py`; удаление в Drive убирает
  документ из поиска — `test_source_sync.py` и E2E `drive.spec.ts` (OAuth в браузере → папка → sync → поиск →
  удаление → sync), там же проверено, что ни один выданный токен не попадает в страницу и ответы API.
  **Отложено:** отмена sync job через `/jobs/{type}/{id}/cancel`; dashboard jobs/sync — Фаза 11.)*
- **Выход:** **релиз 0.3.0**. *(По решению владельца отдельно не выпускался: Google Drive вошёл в релиз 0.4.0.)*

### Фаза 10 — Microsoft 365 (§13)

- Entra app registration и OAuth PKCE; delegated/app permissions и Selected permissions research.
- Site/drive/library/folder picker, Graph listing/download.
- Initial sync, Delta Query, changes, retries, revoke, tests.
- Решения — [ADR-021](adr/0021-microsoft-365-connector.md): delegated `Files.Read.All` + `Sites.Read.All`, один
  tenant, без SDK; отзыв у провайдера невозможен — disconnect локальный. Шаги: 10.0 ADR и спецификации; 10.1
  Instance Settings, OAuth Entra, обобщение портов и API; 10.2 адаптер Graph; 10.3 синхронизация через Delta Query;
  10.4 UI, E2E и security gate. Выполнены 10.0–10.4.
- **Security gate:** как в Фазе 9; предупреждение о широте `Files.Read.All`. *(Пройден: tenant-only authority, PKCE
  и `state`; отказ без обязательных scopes; ротация refresh token; dead grant останавливает расписание; Graph-ссылки
  только в пределах `api_url` — `test_microsoft_oauth.py`, `test_microsoft_graph.py`, `test_microsoft_sources_api.py`,
  `test_microsoft_sync.py`; предупреждение о широте и подсказка об отзыве согласия — UI и `sources.test.tsx`; E2E
  `microsoft.spec.ts` (OAuth → сайт → библиотека → папка → sync → поиск → удаление → sync → disconnect), токены не
  попадают в браузер. **Отложено:** app-only `Sites.Selected` — отдельный ADR при потребности.)*
- **Выход:** **релиз 0.4.0**. *(Выпущен по решению владельца, тег `v0.4.0`; включает также Google Drive (Фаза 9).)*

### Фаза 11 — Production deployment (§13)

- S3-compatible storage и MinIO; Compose profiles, Nginx TLS, production secrets/resource limits.
- Backup/restore, upgrades, retention, worker scaling; сегментация сетей и egress-фильтрация ([DEPLOYMENT.md](DEPLOYMENT.md)).
- Admin jobs/sync dashboard и troubleshooting.
- Решения — [ADR-022](adr/0022-s3-compatible-storage.md) (S3: SigV4 на `httpx`, без SDK) и
  [ADR-023](adr/0023-production-deployment.md) (`compose.prod.yaml`, Nginx, CSP со `style-src 'unsafe-inline'`,
  backup и повторное применение удалений; retention audit logs — Фаза 12). Шаги: 11.0 ADR и спецификации; 11.1
  S3 StorageProvider; 11.2 production-стек и smoke в CI; 11.3 backup/restore, upgrade path, drill; 11.4 отмена jobs
  и страница `/admin/jobs`; 11.5 retention версий, масштабирование, security gate. Выполнены 11.0–11.2 (встроенный
  S3-сервер — versitygw вместо MinIO, чьи community-образы больше не публикуются; `compose.prod.yaml`, Nginx с CSP,
  секреты файлами, `PROCESS_ROLE`, CI-job «Production stack» со smoke через Nginx) и 11.3 (`deploy/scripts/backup.sh`
  и `restore.sh`, CLI `maintenance export-deletions`/`reapply-deletions`/`export-objects`/`import-objects`, restore
  drill и upgrade path с `v0.4.0` в CI), 11.4 (`POST /jobs/{type}/{id}/cancel`, retry отменённых администратором
  ingestion jobs, страница `/admin/jobs`, troubleshooting в DEPLOYMENT §11), 11.5 (retention версий документов и
  неактивных наборов chunks, масштабирование — DEPLOYMENT §9.1, security gate — ADR-023 Implementation notes). **Фаза 11
  завершена.**
- **Security gate (пройден, шаг 11.5):** backup/restore drill; проверка lifecycle удаления; ключ шифрования хранится
  отдельно от backup.

### Фаза 12 — Security hardening (§13)

- Threat model review и RBAC/KB-access audit.
- OAuth, SSRF, upload/parser, archive bomb и prompt injection tests — полный прогон SC-01…SC-09.
- XSS/CSRF/CORS, rate limits, logs, deletion lifecycle.
- Dependency/container scanning и security reporting.
- Решение — [ADR-024](adr/0024-database-owner-and-runtime-roles.md): роль владельца схемы для миграций и
  runtime-роль сервисов (только DML, `audit_logs` append-only), retention журнала аудита (1 год) CLI под ролью
  владельца по расписанию хоста. Шаги: 12.0 ADR-024 и пересмотр threat model (SECURITY_MODEL §17); 12.1 разделение
  ролей БД, `db grant-runtime`, `maintenance prune-audit`, скрипт для существующих инсталляций; 12.2
  RBAC/KB-access audit (инвентаризация маршрутов, матрица ролей); 12.3 прогон SC-01…SC-09 и таблица трассировки;
  12.4 враждебные файлы и документы (XXE, billion laughs, вложенные архивы, polyglot, prompt injection); 12.5 лимит
  `general`, CORS, сквозной тест логов, `GET /audit/events` и страница `/admin/audit`; 12.6 Trivy и `SECURITY.md`;
  12.7 security gate и предрелизный чек-лист (SECURITY_MODEL §19). Выполнены 12.0, 12.1 (владелец схемы и
  runtime-роль в initdb, `db grant-runtime` в `migrate`, отказ старта в production с ролью владельца,
  `maintenance prune-audit` по таймеру хоста, `deploy/scripts/split-db-roles.sh`, upgrade path с `v0.4.0` через
  него в CI; весь набор integration-тестов работает под runtime-ролью) и 12.2 (таблица всех маршрутов с видом
  доступа — SECURITY_MODEL §3.6, тест инвентаризации и матрица ролей, уровней доступа к KB, личных данных и CSRF на
  настоящих PostgreSQL и Redis; расхождений не найдено), 12.3 (трассировка SC-01…SC-09 к тестам —
  SECURITY_MODEL §18.2, `tests/security_scenarios.py` с проверкой ссылок в CI, прогон сценариев), 12.4 (отказ
  `unsafe_content` при DTD и сущностях в XML-частях DOCX/XLSX до парсера, вложенные архивы и polyglot, XXE и
  billion laughs на настоящем Docling, враждебные документы через pipeline и чат — SECURITY_MODEL §9, §10), 12.5
  (лимит `general` на пользователя и на IP без health и SSE-потока, `RATE_LIMIT_GENERAL_PER_MINUTE`; `https` в
  `CORS_ORIGINS` в production и тест ответов чужому origin; сквозной тест логов на DEBUG с маркерными значениями;
  `GET /audit/events`, `GET /audit/events/{id}` и страница `/admin/audit` — SECURITY_MODEL §11–§14), 12.6 (Trivy
  для всех образов production-стека в CI, `deploy/scripts/scan-images.sh`, исключения только для сторонних образов
  с обоснованием и сроком; образы ставят обновления безопасности базового образа, pip удалён, `web` на официальном
  `nginx` 1.30.7; `SECURITY.md` — поддерживаемые версии и проверка зависимостей и образов) и 12.7 (security gate
  и предрелизный прогон — SECURITY_MODEL §19.1). **Фаза 12 завершена.**
- **Security gate (пройден, шаг 12.7):** threat model пересмотрена, все её пробелы закрыты (SECURITY_MODEL §17);
  инвентаризация маршрутов и матрица ролей без расхождений; SC-01…SC-09 трассируются к тестам и проходят;
  враждебные файлы и документы; общий rate limit; сквозной тест логов; журнал аудита только на чтение; CORS;
  Trivy и dependency audit без исправимых CRITICAL/HIGH; предрелизный чек-лист — SECURITY_MODEL §19.1.
- **Выход (вместе с Фазой 11):** **релиз 0.5.0**. *(Выпущен по решению владельца после security gate 12.7, тег `v0.5.0`.)*

### Фаза 13 — Open-source release (§13)

- README, diagrams, quick start, configuration/deployment guides.
- Connector/provider development guides, backup/restore, troubleshooting.
- CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, LICENSE, NOTICE.
- CHANGELOG, SemVer, GitHub Release, demo, roadmap, Discussions.
- Решение — [ADR-025](adr/0025-semver-and-contract-stability.md): публичный контракт 1.x, ломающие
  изменения, deprecation, обновление и patch-релизы, CHANGELOG и GitHub Release, snapshot OpenAPI. Шаги: 13.0 ADR-025;
  13.1 стабилизация контрактов и snapshot OpenAPI; 13.2 CHANGELOG и workflow релизов; 13.3 README и диаграммы;
  13.4 руководства администратора; 13.5 руководства для разработчиков провайдеров и коннекторов; 13.6
  CODE_OF_CONDUCT, CONTRIBUTING, шаблоны; 13.7 демо; 13.8 release gate 1.0.0. Публичная документация — на
  английском (README, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, руководства) с кратким `README.ru.md`;
  спецификации и ADR — на русском.
- **Выполнено:** 13.0 (ADR-025), 13.1 (snapshot OpenAPI, `scripts/openapi_compat.py`, API_CONTRACTS без
  [Proposed]), 13.2 (`CHANGELOG.md`, `version.py notes`, `release.yml`; GitHub Releases для v0.1.0, v0.4.0, v0.5.0),
  13.3 (README на английском с диаграммами, `README.ru.md`), 13.4 (руководства администратора `docs/guides/`),
  13.5 (руководства разработчика провайдеров и коннекторов), 13.6 (CODE_OF_CONDUCT, CONTRIBUTING и SECURITY на
  английском, шаблоны), 13.7 (демо `compose.demo.yaml` с проверкой в CI), 13.8 (release gate 1.0.0 —
  [SECURITY_MODEL.md §19.2](SECURITY_MODEL.md); upgrade path в CI с `v0.5.0`).
- **Фаза 13 завершена;** 1.0.0 выпущен 2026-11-30 (тег `v1.0.0`).
- **Выход:** **релиз 1.0.0** — стабильные contracts и production readiness (§19).

### Фаза 14 — OIDC Single Sign-On (§5, §14)

Первая фаза после 1.0.0 (blueprint §14 «Enterprise access»: «OIDC — следующая фаза»). Решение —
[ADR-026](adr/0026-oidc-single-sign-on.md): один провайдер OpenID Connect на инсталляцию, Authorization
Code + PKCE, `state` с привязкой к cookie браузера и `nonce`, проверка ID token (`PyJWT`, только `RS256`/`PS256`/
`ES256`), личность (`iss`, `sub`) в `user_identities`, режимы `link_only` и `auto` с проверенным email и списком
доменов, сессии ADR-013 без изменений, выключаемый вход по паролю. Группы IdP, несколько IdP, SAML/SCIM и
RP-initiated logout — вне фазы.

| Шаг | Содержание |
|---|---|
| 14.0 | ADR-026 и план фазы (этот раздел) — утверждены 2026-11-30 |
| 14.1 | Спецификации: SECURITY_MODEL §4.7 и threat model, API_CONTRACTS (маршруты, коды, `system/settings`), DATABASE_SCHEMA, DEPLOYMENT (переменные, allowlist `identity`) |
| 14.2 | Конфигурация и клиент IdP: Instance Settings, `EgressPurpose.IDENTITY`, discovery, JWKS, обмен кода, проверка ID token за портом `IdentityProvider`; unit-тесты подписи, алгоритмов, claims, сроков, `nonce` |
| 14.3 | Миграция `0018` (`user_identities`, `sessions.auth_method`), use cases start/callback, связывание и provisioning; integration-тесты на PostgreSQL и Redis (повтор `state`, нет cookie привязки, `email_verified=false`, чужой домен, смена email, отключённый пользователь) |
| 14.4 | API `auth/oidc/*`, `PASSWORD_LOGIN_ENABLED`, `password_not_set`, лимиты, audit, `system/settings`; route inventory, snapshot OpenAPI, CHANGELOG |
| 14.5 | Личности пользователя: `GET`/`DELETE /users/{id}/identities` с отзывом OIDC-сессий; frontend — кнопка входа, ошибки `/login?error=`, раздел Sign-in в карточке пользователя и `/account` |
| 14.6 | E2E с фейковым IdP (`deploy/e2e/fake_oidc.py`) в CI; руководство `docs/guides/sso.md` (Keycloak, Entra ID, Google Workspace) |
| 14.7 | Security gate фазы (SECURITY_MODEL §19); выпуск 1.1.0 — по решению владельца |

- **Security gate:** все контрольные проверки ADR-026 «Security considerations» автоматизированы; токены IdP не
  попадают в БД, логи, audit и ответы API (сквозной тест логов); вход по паролю при `PASSWORD_LOGIN_ENABLED=false`
  отклоняется; контрольные сценарии SC-01…SC-09 проходят без изменений.
- **Выполнено:** 14.0 (ADR-026 утверждён), 14.1 (спецификации: SECURITY_MODEL §4.7, audit и threat model;
  API_CONTRACTS — маршруты с пометкой **Планируется**; DATABASE_SCHEMA; DEPLOYMENT §3, §7.6), 14.2 (настройки
  `OIDC_*` и `PASSWORD_LOGIN_ENABLED`, назначение `identity`, порт `IdentityProvider`, `OidcClient` на `PyJWT`;
  `test_oidc_client.py` против фейкового IdP — подделанные и враждебные ID token), 14.3 (миграция `0018`,
  `application/auth/oidc.py` — start и callback, связывание `link_only`/`auto`, `sessions.auth_method`, поле
  `method` в audit входа; `test_oidc_sign_in.py` на PostgreSQL и Redis — повтор `state`, нет или чужая cookie
  привязки, `email_verified=false`, чужой домен, смена email, другой `sub` с тем же email, отключённый
  пользователь, `return_to` вне списка, лимит start), 14.4 (маршруты `auth/oidc/config|start|callback`, cookie
  привязки, `PASSWORD_LOGIN_ENABLED` — вход, активация и ссылки, `password_not_set`, `SessionItem.auth_method`,
  раздел `auth` в `system/settings`, CLI `oidc check`, переменные в `compose.prod.yaml`; `test_oidc_api.py`), 14.5
  (`GET`/`DELETE /users/{id}/identities` с отзывом OIDC-сессий, `User.has_password`; кнопка входа через IdP и
  сообщения `/login?error=` на `/login`, скрытие формы пароля, раздел Sign-in в карточке пользователя, способ входа
  сессий и отключённый пароль на `/account`), 14.6 (`deploy/e2e/fake_oidc.py` — discovery, JWKS, ID token `RS256`,
  PKCE; `apps/e2e/tests/sso.spec.ts` в CI — вход приглашённого, отвязка завершает OIDC-сессию, отказ, незнакомый и
  неподтверждённый email, коды и токены IdP не попадают в браузер; руководство `docs/guides/sso.md`; выявлено:
  Entra ID не выдаёт `email_verified`, первый вход через него отклоняется), 14.7 (security gate — SECURITY_MODEL
  §19.3: canary-тест логов входа через IdP; образы redis и versitygw с обновлениями Alpine; открытый вопрос §20 п.6
  по Entra ID).
- **Выход:** вход через корпоративный IdP с E2E в CI; **релиз 1.1.0** — выпущен 2026-12-03 (тег `v1.1.0`).

### Фаза 15 — Сброс пароля по электронной почте (§5)

Пользователь восстанавливает доступ сам, без администратора и CLI (PRODUCT_SPEC §9: «сброс пароля по email — при
наличии почтовой инфраструктуры»). Решение — [ADR-027](adr/0027-password-reset-by-email.md): порт `MailSender` и
адаптер SMTP на stdlib с обязательным TLS и сетевой политикой ADR-007 (назначение `mail`, DNS pinning), одноразовый
токен на 30 минут (в БД — SHA-256), выпуск токена и отправка письма в Celery (очередь `mail`), одинаковый ответ для
любого email, отзыв всех сессий после сброса. Отправка ссылок активации письмом — вне фазы.

| Шаг | Содержание |
|---|---|
| 15.0 | ADR-027 и план фазы (этот раздел) — утверждены 2026-12-03 |
| 15.1 | Почтовая инфраструктура: Instance Settings `SMTP_*`, `EgressPurpose.MAIL` и схемы `smtp`/`smtps` в allowlist, порт `MailSender`, адаптер SMTP (TLS, DNS pinning), CLI `mail check`; unit-тесты (нет `STARTTLS`, внутренний адрес без allowlist, metadata, сертификат, секрет не в логах) |
| 15.2 | Миграция `0019` (`password_reset_tokens`, причина отзыва `password_reset`), use cases запроса, отправки и сброса, задача worker, очистка истёкших токенов; integration-тесты на PostgreSQL и Redis |
| 15.3 | API `auth/password/reset-request` и `auth/password/reset`, `password_reset_enabled`, раздел `smtp` в `system/settings`, лимиты, audit; route inventory, snapshot OpenAPI, API_CONTRACTS |
| 15.4 | Frontend: «Forgot password?» на `/login`, страницы `/forgot-password` и `/reset-password` |
| 15.5 | Фейковый SMTP-сервер (`deploy/e2e/fake_smtp.py`) и E2E в CI |
| 15.6 | Документация (SECURITY_MODEL, DEPLOYMENT, руководство по настройке), CHANGELOG; выпуск — по решению владельца |

- **Security gate:** все проверки ADR-027 «Security considerations» автоматизированы; токен, ссылка, пароли и
  SMTP-пароль не попадают в логи, audit, ответы API и сообщения брокера; ответ на запрос сброса не различает
  существование учётной записи; контрольные сценарии SC-01…SC-09 проходят без изменений.
- **Выполнено:** 15.0 (ADR-027 утверждён), 15.1 (`SMTP_*`, назначение `mail` и схемы `smtp`/`smtps`,
  `SmtpMailSender` на `smtplib` с pinning адреса и обязательным TLS, CLI `mail check`; `test_mail_smtp.py` против
  фейкового relay), 15.2 (миграция `0019`, `application/auth/password_reset.py` — запрос, выдача токена и письмо в
  worker очереди `mail`, сброс с отзывом сессий; `test_password_reset_flow.py`, `test_mail_task.py`), 15.3
  (маршруты `auth/password/reset-request|reset`, `password_reset_enabled`, раздел `smtp` в `system/settings`;
  `test_password_reset_api.py`, snapshot OpenAPI без ломающих изменений), 15.4 («Forgot password?», страницы
  `/forgot-password` и `/reset-password`; Vitest), 15.5 (`deploy/e2e/fake_smtp.py` — `STARTTLS`, `AUTH PLAIN`,
  CA через общий volume; `apps/e2e/tests/password-reset.spec.ts` в CI), 15.6 (SECURITY_MODEL §4.8, §8, §13,
  §17, §18; DEPLOYMENT §7.7; `docs/guides/configuration.md`; CHANGELOG `Unreleased`).
- **Выход:** сброс пароля по email с E2E в CI; выпуск — по решению владельца.

### Фаза 17 — Учёт токенов и стоимости AI

Администратор видит расход токенов и денег по дням, провайдерам, моделям, ассистентам, пользователям, KB и видам
операций — только на реальных данных провайдера. ТЗ — [docs/specs/ai-usage-and-costs.md](specs/ai-usage-and-costs.md),
решение — [ADR-031](adr/0031-ai-usage-and-cost-accounting.md) (утверждён 2026-12-05): usage из ответов провайдеров (включая
embeddings, кэш, reasoning, время локальной модели и частичный usage остановленных ответов), события
`ai_usage_events` (append-only), прайс-лист с историей, оценка в `numeric(24,12)` без округления, агрегаты `ai_usage_rollups`, фактические
суммы из OpenAI Costs API и Anthropic Analytics API по admin-ключу, право `usage.read` (только Administrator),
личная статистика, лимиты расходов (жёсткие и нежёсткие) с уведомлениями в системе и по почте. Миграции `0024`
(события, агрегаты, прайс-лист), `0025` (пересчёт), `0026` (billing), `0027` (лимиты и уведомления); `0023` —
Фаза 16 (кто сливается вторым, перепривязывает `down_revision`). Frontend (`/admin/usage`, «Мой расход»,
уведомления) — отдельно по макетам Stitch.

**Состояние (2026-12-05):** backend шагов 17.1–17.8 реализован в `Unreleased` (API — API_CONTRACTS §2.19,
руководство — [docs/guides/usage-and-costs.md](guides/usage-and-costs.md)). Не сделано: нагрузочный тест агрегатов
на 10 млн событий (шаг 17.4), фейковые billing-серверы в E2E (шаг 17.5 покрыт contract- и integration-тестами с
фейковым клиентом), Redis-кэш расхода лимита на 60 с (ADR-031 §9) — расход считается запросом к агрегатам на
каждой проверке; пороги проверяются раз в 5 минут после агрегирования, а не сразу после записи события.

| Шаг | Содержание | Файлы (основные) | Тесты |
|---|---|---|---|
| 17.0 | ADR-031 и план фазы (этот раздел), ответы на вопросы ТЗ §7 — утверждены 2026-12-05 | `docs/adr/0031-…`, `docs/adr/README.md`, этот файл | Проверка ссылок |
| 17.1 | Usage в портах и адаптерах: `UsageReport` (кэш, запись кэша, reasoning, `compute_ms`, `provider_request_id`), `UsageMeter` в `stream_chat`, `EmbeddingResult` из `embed`, `stream_options` у OpenAI-compatible с откатом | `application/ai/ports.py`, `infrastructure/integrations/ai/*`, вызывающие места embeddings, фейковые провайдеры тестов | Unit и contract на записанных ответах: все поля usage OpenAI, Anthropic (кумулятивный `message_delta`, кэш), Ollama (`prompt_eval_count`, `total_duration`), OpenAI-compatible без usage и с `400` на `stream_options`; частичный usage при остановке; сумма под-батчей embeddings |
| 17.2 | Миграция `0024` (`ai_usage_events`, `ai_usage_rollups`, `model_prices` со встроенными ценами, `provider_billing_*`, `usage_recalculation_jobs`, право `usage.read`, `generation_runs.usage_event_id`), колоночные гранты в `roles.py`, порт `UsageRecorder`, запись событий из чата, индексации, поиска, теста профиля и `eval run`, задача rollup, `maintenance prune-usage`, Instance Settings retention | `alembic/versions/0024_…`, `infrastructure/db/*`, `infrastructure/db/roles.py`, `application/usage/*`, `application/chat/send.py`, `application/ingestion/indexing.py`, `workers/*`, `cli/*` | Integration на PostgreSQL: чат успешный / остановленный / с ошибкой / отключение клиента; повтор job индексации не дублирует события; сбой записи не ломает ответ; runtime-роль не может `UPDATE` токенов и `DELETE`; rollup по окну; prune; миграция на чистой БД и upgrade path с `v1.1.0` |
| 17.3 | Прайс-лист и расчёт: выбор цены по дате, `exact`/`prefix`, ступень длинного контекста, локальные модели `0`, `NULL` без цены, пересчёт job `usage` | `application/usage/pricing.py`, `workers/tasks/usage.py` | Unit: формула в `Decimal` без float и без потери сверхмалых сумм ($0.00000014), OpenAI с кэшем, Anthropic с кэшем, Haiku свыше 100 000, экономия на кэше; integration: пересчёт периода, один активный пересчёт |
| 17.4 | API статистики и прайс-листа под макет `/admin/usage` (ТЗ §3.8: `interval=auto`, `compare=previous`, `metrics`, `source` точки `billed`/`estimate`/`mixed`, разбивка с суммой за месяц и спарклайном одним запросом, `group_by=error_code`), `type=usage` в `/jobs`, audit, лимит `usage_export` | `api/v1/usage/*`, `api/v1/jobs/*`, `application/audit_events.py`, `tests/route_inventory.py`, snapshot OpenAPI, `docs/API_CONTRACTS.md` | API: права (без `usage.read` → `403` везде; Knowledge Manager, Member и Auditor → `403`), фильтры, группировки, пустой период, границы, cursor, CSV-инъекции и лимит строк, блок полноты данных; `scripts/openapi_compat.py --against-release` без ломающих изменений; производительность агрегатов на 10 млн событий (90 дней < 300 мс) |
| 17.5 | Billing: `EgressPurpose.BILLING`, порт `BillingProvider`, адаптеры OpenAI Costs и Anthropic Analytics (фиксированные хосты), настройки и admin-ключ (ADR-016), beat раз в час и ручная синхронизация, сверка `reconciliation`; фейковые billing-серверы | `core/network/policy.py`, `infrastructure/integrations/billing/*`, `api/v1/providers/billing*`, `deploy/e2e/fake_openai_billing.py` (или расширение существующих фейков), `deploy/*/plummy.toml` | Перезапись дня, пагинация и HTTP 410, `amount` как `Decimal` (доллары у OpenAI, центы у Anthropic), неверный и не-admin ключ, `egress_denied`, rate limit, `scope_filter`, ключ не возвращается и не логируется, ключ не уходит на `base_url` провайдера |
| 17.6 | Личная статистика `/me/usage/*` (токены, оценка, по ассистентам, свой лимит) | `api/v1/me/*` | Только свои события; `user_id` в фильтре → `422` |
| 17.8 | Лимиты расходов и уведомления (ADR-031 §9): `usage_limits` (жёсткий / нежёсткий), `usage_limit_alerts`, `notifications`, `/usage/limits`, `/me/notifications`, проверка жёсткого лимита до вызова провайдера в чате, поиске и индексации (`usage_limit_reached`), уведомления в системе и письма на порогах | `application/usage/limits.py`, `application/notifications/*`, `api/v1/usage/limits*`, `api/v1/me/notifications*`, `application/chat/send.py`, `application/retrieval/use_cases.py`, `application/ingestion/indexing.py` | Жёсткий лимит блокирует до вызова провайдера, нежёсткий — нет; начатый ответ не обрывается; порог уведомляет один раз в месяц (в системе и по почте); лимит `user` уведомляет и самого пользователя; без почты — без ошибки; чужие уведомления недоступны; права на изменение |
| 17.7 | Документация: DATABASE_SCHEMA, SECURITY_MODEL §3, §8, §13, §17, §18, DEPLOYMENT (retention, allowlist `billing`), ARCHITECTURE, `docs/guides/usage-and-costs.md` (admin-ключ, отдельный проект/workspace), CHANGELOG `Unreleased` | `docs/*`, `CHANGELOG.md` | `scripts/tests/test_public_docs.py` |

- **Security gate:** пункты ADR-031 «Security considerations» автоматизированы; admin-ключ не попадает в API, логи,
  audit и брокер; в событиях нет текста; `group_by` и фильтры — закрытые списки; SC-01…SC-09 проходят без изменений.
- **Выход:** usage собирается со всех вызовов провайдеров, API статистики, прайс-лист и billing-синхронизация
  покрыты тестами; pytest, ruff, mypy проходят в Docker-стеке; выпуск — по решению владельца.

**Риски:**

- Anthropic Analytics API — beta: версия заголовка может смениться; адаптер с константой и contract-тестом.
- Остановленные ответы OpenAI без usage и KV-кэш Ollama занижают оценку; расхождение видно в сверке.
- Billing API считает всю организацию у провайдера: без отдельного проекта/workspace суммы включают чужие расходы.
- Цены провайдеров меняются: встроенный прайс-лист устаревает; администратор правит цены, новые версии добавляют
  строки миграцией.
- Объём событий при массовой индексации: проверяется нагрузочным тестом шага 17.4.

**Решения владельца (2026-12-05):** статистику всей инсталляции видит только Administrator; личная статистика и
billing-синхронизация — в этой фазе; лимиты — в этой фазе, уведомления в системе и по почте, жёсткость лимита
выбирает администратор; сроки хранения — по умолчанию (400 дней / 5 лет).

### Фаза 18 — Локальная embedding-модель BGE-M3

Администратор выбирает, чем строить векторы: внешним API или моделью `BAAI/bge-m3` на своём сервере. Решения —
[ADR-042](adr/0042-switching-embedding-profile.md) (смена embedding-профиля баз знаний без остановки поиска) и
[ADR-043](adr/0043-local-bge-m3-embeddings.md) (модель, сервис, скачивание, память), утверждены 2026-12-30.

| Шаг | Содержание | Состояние |
|---|---|---|
| 18.1 | Смена профиля KB: миграция `0036`, фоновый перевод, атомарное переключение, откат, удаление ненужных векторов | Готово |
| 18.2 | `embedding-service` на ONNX Runtime (CPU): очередь, загрузка по первому запросу, выгрузка вручную и по таймауту | Готово |
| 18.3 | Скачивание с Hugging Face: фиксированная revision, SHA-256, возобновление, атомарная установка; миграция `0037` | Готово |
| 18.4 | Провайдер `local_bge_m3`, API `settings/embedding-providers`, страница «Модели эмбеддингов» | Готово |
| 18.5 | Compose-профиль `local-embeddings`, образ релиза, CI, E2E с крошечной моделью, руководство | Готово |
| 18.6 | GPU: `compose.gpu.yaml`, образ с CUDA, FP16. Экспериментально: нужна проверка на NVIDIA | Не начато |

Sparse-векторы BGE-M3 для hybrid retrieval — отдельное решение (новый ADR); ColBERT не планируется.

## 3. Релизы (§19)

| Релиз | Содержание | Фазы |
|---|---|---|
| 0.1.0 | Docker Compose deployment, локальная аутентификация и KB-level авторизация, LLM-провайдеры, upload PDF/DOCX и асинхронная индексация, hybrid retrieval, streamed chat, проверяемые citations и in-app viewer, тесты изоляции KB и пользователей, базовый audit, документация и quick start | 0–8 + минимальный пакет Фазы 13 (README, LICENSE, NOTICE, CONTRIBUTING, SECURITY, quick start) |
| 0.2.0 | XLSX/CSV и RAG improvements | Доработка 5–6 |
| 0.3.0 | Google Drive | 9 |
| 0.4.0 | Microsoft 365 | 10 |
| 0.5.0 | Hardening, admin, backups | 11–12 |
| 1.0.0 | Стабильные contracts и production readiness | 13 |
| 1.1.0 | OIDC Single Sign-On (выпущен 2026-12-03) | 14 |

Перед каждым релизом — контрольный список §20 blueprint и [SECURITY_MODEL.md §19](SECURITY_MODEL.md).

**Версии ([ADR-009](adr/0009-automatic-versioning.md)).** Между релизами каждый коммит автоматически повышает
`VERSION`: `0.1.0-dev.1`, `0.1.0-dev.2`, … Релиз выпускается командой `python3 scripts/version.py release`
(→ `0.1.0`, тег `v0.1.0`), после чего разработка продолжается с `0.2.0-dev.1`. С шага 13.2 `release` переносит
раздел `Unreleased` [CHANGELOG.md](../CHANGELOG.md) в раздел версии, а workflow `release.yml` по пушу тега создаёт
GitHub Release с этим текстом ([ADR-025](adr/0025-semver-and-contract-stability.md) §5). Номера релизов остаются привязанными
к таблице выше. В Фазе 1 версия backend, frontend и Docker-образов берётся из `VERSION`, а CI проверяет её рост
(`python3 scripts/version.py check`).

## 4. Первые семь рабочих сессий (§21)

| # | Сессия | Фаза |
|---|---|---|
| 1 | GitHub repository, README, Apache 2.0 LICENSE, NOTICE, .gitignore, docs, GitHub Project | 0 |
| 2 | FastAPI backend, Pydantic Settings, logging, health endpoints, pytest, Ruff | 1 |
| 3 | React + TypeScript + Vite, Chakra UI, Redux Toolkit, RTK Query, router | 1 |
| 4 | PostgreSQL + pgvector и Redis через Compose; SQLAlchemy async и Alembic | 1 |
| 5 | Celery worker, тестовая задача, retry и наблюдаемое состояние (выполнено) | 1 |
| 6 | User, роли и permissions, миграции; `instance_state` и `plummy.cli admin create` (выполнено в этапе «Bootstrap & Authentication») | 2 |
| 7 | Минимальный auth flow и защищённый endpoint; обновить docs и зафиксировать milestone (выполнено в этапе «Bootstrap & Authentication») | 3 (начало) |

## 5. Контрольные сценарии по фазам

| Сценарий ([SECURITY_MODEL.md §18.1](SECURITY_MODEL.md)) | Фаза первого теста |
|---|---|
| SC-01 Нет доступа к одной из KB ассистента | 7 (API), 8 (E2E) |
| SC-02 Administrator приложения расширяет allowlist | 3–4 |
| SC-03 Повторная первоначальная настройка | 3 |
| SC-04 Параллельное создание первого администратора | 3 |
| SC-05 Документ KB без доступа по прямому запросу | 5 |
| SC-06 Локальный Ollama по разрешённому адресу | 4 |
| SC-07 Разрешённый hostname → запрещённый адрес | 4 |
| SC-08 Prompt injection во внешнем документе | 6, 9 |
| SC-09 Повторный ingestion обработанной версии | 5 |

## 6. Уточнения к blueprint

| Вопрос | Решение в этом roadmap | Требует подтверждения |
|---|---|---|
| Фаза 5 тестирует XLSX/CSV, а релиз 0.1.0 включает только PDF/DOCX, XLSX/CSV — 0.2.0 | Pipeline Фазы 5 принимает все форматы MVP; гарантированное качество structure-aware для XLSX/CSV (sheet/row) — в 0.2.0 | Да |
| Фаза 13 (open-source release) идёт после 0.1.0, хотя 0.1.0 — первый публичный релиз, а §17 советует публиковать skeleton рано | Минимальный open-source пакет выпускается с 0.1.0; Фаза 13 завершает его к 1.0.0 | Да |
| Web-setup в blueprint не привязан к фазе | Серверный bootstrap (CLI) — Фаза 2; web-setup — Фаза 3; wizard UI — Фаза 8 | Нет (ADR-006) |

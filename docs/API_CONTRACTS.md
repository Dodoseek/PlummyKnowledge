# PlummyKnowledge — API Contracts

| | |
|---|---|
| Статус | v1.0 (выпущен 2026-11-30) — реализованные группы и SSE образуют публичный контракт 1.x ([ADR-025](adr/0025-semver-and-contract-stability.md)); строки с пометкой **Вне 1.0** не реализованы и в контракт не входят |
| Источник | [PROJECT_BLUEPRINT.md](PROJECT_BLUEPRINT.md) §5, §6, §10, §12 |
| Решения | [ADR-005](adr/0005-assistant-access-model.md), [ADR-006](adr/0006-initial-setup-and-system-configuration.md) (группы `setup`, `system`), [ADR-007](adr/0007-network-access-and-local-llm.md), [ADR-008](adr/0008-unified-document-ingestion.md), [ADR-010](adr/0010-api-error-format.md), [ADR-016](adr/0016-secret-encryption.md) |
| Связанные документы | [ARCHITECTURE.md](ARCHITECTURE.md), [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md), [SECURITY_MODEL.md](SECURITY_MODEL.md) |

**Как читать.** Общие правила, группы endpoints, SSE-события и требования к цитатам нормативны. Реализованные
пути, поля, коды ошибок, права и лимиты — публичный контракт 1.x: ломающие изменения только в major, устаревание —
через deprecation ([ADR-025](adr/0025-semver-and-contract-stability.md)). Строки и пункты с пометкой **Вне 1.0** —
намерение без реализации; их появление в 1.x будет добавлением (minor). Изменение публичного API требует ADR (§15).

Источник истины по полям и схемам — OpenAPI-схема FastAPI (`/api/v1/openapi.json`); её snapshot хранится в
`apps/backend/tests/contract/openapi.snapshot.json` и сверяется в CI. Совместимость с последним релизом проверяет
`scripts/tests/test_openapi_compatibility.py`; таблицы этого документа сверяются со snapshot
(`scripts/tests/test_api_contracts_doc.py`).

---

## 1. Общие правила (§10)

### 1.1 Версионирование

- Все endpoints — под префиксом `/api/v1` (§10).
- Ломающее изменение = новая версия префикса или ADR с планом миграции. Добавление необязательных полей в ответ
  ломающим не считается; клиенты обязаны игнорировать неизвестные поля.
- Стабильность контрактов — с релиза 1.0.0 (§19): что входит в контракт, что считается ломающим изменением и
  как устаревают части API — [ADR-025](adr/0025-semver-and-contract-stability.md).

### 1.2 DTO

- Запросы и ответы — Pydantic v2 DTO (§10). ORM entities **никогда** не отдаются напрямую (§10).
- Request DTO запрещают неизвестные поля (`extra="forbid"`), чтобы клиент не мог передать, например,
  `user_id`, `role` или `permissions` в обход правил.
- Write-only поля (секреты, пароли) никогда не появляются в ответах (§12).
- Формат: JSON, `snake_case`, UUID — строки, время — ISO 8601 UTC (`2026-11-17T12:00:00Z`).

### 1.3 Контекст запроса (§5, [ADR-012](adr/0012-single-organization-deployment.md))

- Инсталляция принадлежит одной организации: идентификатора организации в API нет.
- Пользователь, его роли и permissions определяются **только** из проверенной сессии; клиент не передаёт их в путях,
  query, заголовках или теле.
- Без аутентификации (scope `public`): `health`, `setup`, `auth/login`, `auth/logout`, `auth/activate`; с Фазы 14 —
  `auth/oidc/config`, `auth/oidc/start`, `auth/oidc/callback` ([ADR-026](adr/0026-oidc-single-sign-on.md)).
- Нет сессии → `401 unauthenticated` (`session_revoked` для отозванной). Ресурс, к которому у пользователя нет даже
  права чтения (KB без доступа, чужой диалог), → `404 not_found` (не раскрываем существование). Ресурс доступен для
  чтения или endpoint требует permission, которой нет, → `403 permission_denied`.

### 1.4 Аутентификация и CSRF (§5) — детали в [SECURITY_MODEL.md §4](SECURITY_MODEL.md#4-authentication-и-сессии)

- Серверная сессия с непрозрачным токеном в cookie `__Host-pk_session` (`HttpOnly; Secure; SameSite=Lax`)
  ([ADR-013](adr/0013-auth-session-strategy.md)). Заголовок `Authorization` не используется; refresh tokens нет.
- Для небезопасных методов (`POST`, `PUT`, `PATCH`, `DELETE`) с действующей сессией обязателен заголовок
  `X-CSRF-Token` — токен, привязанный к сессии и полученный в теле `Session` (§2.2). Для всех небезопасных методов
  `Origin` (или `Referer`) должен совпадать с origin `PUBLIC_URL` или `CORS_ORIGINS`. Нарушение → `403 csrf_failed`.

### 1.5 Формат ошибок ([ADR-010](adr/0010-api-error-format.md), реализовано)

Единый формат (§10) на базе RFC 9457, `Content-Type: application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Permission denied",
  "status": 403,
  "code": "permission_denied",
  "detail": "You do not have permission to manage this knowledge base.",
  "correlation_id": "01JD0Z7Q6Y3T9V2K8M4N5P6R7S",
  "errors": [
    { "field": "body.name", "code": "string_too_long", "message": "String should have at most 200 characters" }
  ]
}
```

Правила (ADR-010):

- `type` = `about:blank`; `title` — фраза HTTP-статуса; `status` = HTTP-статус.
- `code` — обязательный стабильный идентификатор; клиенты ветвятся по `code`, а не по `title`/`detail`.
- `correlation_id` — всегда, равен заголовку ответа `X-Request-ID`.
- `detail` — необязателен, отсутствует у `5xx`. `detail` и `errors[].message` не содержат секретов, stack traces,
  SQL, переданных значений, содержимого документов или сведений об объектах, недоступных пользователю.
- `errors` — только у `validation_error` и `invalid_query_parameter`. `field` — путь через точку с источником
  (`body.…`, `query.…`, `path.…`, `header.…`); `code` — тип ошибки Pydantic (`missing`, `int_parsing`, …) или
  прикладной код.
- Статус без прикладного кода: прочие `4xx` → `bad_request`, прочие `5xx` → `internal_error`.
- Исключение: `503` от `GET /health/ready` — `application/json` со статусом проверок (§2.1).

| HTTP | `code` | Когда |
|---|---|---|
| 400 | `bad_request` | Некорректный запрос, не связанный с валидацией полей |
| 400 | `activation_token_invalid` | Ссылка активации неверна, истекла, использована или пользователь уже не `invited` — одинаково для всех причин ([ADR-015](adr/0015-user-activation-links.md)) |
| 401 | `unauthenticated` | Нет сессии, сессия истекла или пользователь неактивен |
| 401 | `session_revoked` | Сессия отозвана (§12) |
| 401 | `invalid_credentials` | Логин — одинаково для неизвестного email, неверного пароля и отключённого пользователя |
| 403 | `csrf_failed` | Нет/неверный `X-CSRF-Token` или `Origin` |
| 403 | `password_login_disabled` | Вход по паролю выключен (`PASSWORD_LOGIN_ENABLED=false`, [ADR-026](adr/0026-oidc-single-sign-on.md) §6): `POST /auth/login` и `POST /auth/activate` (до проверки пароля или ссылки), `POST /users/{id}/activation` |
| 403 | `permission_denied` | Недостаточно прав |
| 403 | `assistant_unavailable` | Ассистент собственного диалога пользователя стал недоступен ([ADR-005](adr/0005-assistant-access-model.md)) |
| 403 | `setup_token_invalid` | Bootstrap token неверен, истёк или погашен ([ADR-006](adr/0006-initial-setup-and-system-configuration.md)) |
| 404 | `not_found` | Нет ресурса или нет доступа к нему |
| 405 | `method_not_allowed` | Метод не поддерживается маршрутом; заголовок `Allow` |
| 409 | `conflict` | Конфликт состояния (уникальность, версия) |
| 409 | `sync_in_progress` | Для источника уже есть активный sync (§7, [ADR-020](adr/0020-google-drive-connector.md)) |
| 409 | `email_taken` | Email уже занят пользователем, который не удалён |
| 409 | `group_name_taken` | Имя группы (без учёта регистра) уже занято |
| 409 | `last_administrator` | Операция оставила бы инсталляцию без активного администратора |
| 409 | `cannot_modify_self` | Администратор пытается отключить или удалить собственную учётную запись |
| 409 | `password_not_set` | Смена пароля у пользователя, который входит только через IdP ([ADR-026](adr/0026-oidc-single-sign-on.md) §5) |
| 409 | `invalid_user_state` | Действие невозможно в текущем статусе пользователя (например, перевыпуск ссылки для `active`) |
| 409 | `setup_already_completed` | Инсталляция уже инициализирована ([ADR-006](adr/0006-initial-setup-and-system-configuration.md)) |
| 409 | `reindex_required` | Операция требует переиндексации (смена модели или параметров векторов embedding profile, §5) |
| 409 | `embedding_profile_in_use` | Удаление векторов: профиль использует база знаний или идущая миграция (§2.8) |
| 409 | `embedding_migration_running` | База знаний уже переводится на другой embedding-профиль; также — изменение состава KB или профиля её ассистента (§2.21) |
| 409 | `embedding_migration_incomplete_group` | Базы знаний одного ассистента переводятся вместе; в теле — `missing_knowledge_base_ids` и `assistant_ids` (§2.21) |
| 409 | `provider_name_taken` | Имя AI-провайдера (без учёта регистра) уже занято неудалённым провайдером |
| 409 | `provider_in_use` | Провайдер используется embedding profile (позднее — ассистентами) и не может быть удалён |
| 409 | `model_id_taken` | У провайдера уже есть модель с таким model ID |
| 409 | `embedding_profile_name_taken` | Имя embedding profile (без учёта регистра) уже занято |
| 409 | `knowledge_base_name_taken` | Имя базы знаний (без учёта регистра) уже занято |
| 409 | `source_unavailable` | Upload: источник `upload` базы знаний отсутствует или не активен |
| 409 | `no_version` | Reindex: у документа нет версии, которую можно обработать |
| 409 | `job_not_retryable` | Retry: job не в `failed`/`dead` и не отменён администратором (`cancelled_by_admin`), документ удалён, у документа уже есть активный job или версия удалена; sync jobs не повторяются |
| 409 | `job_not_cancellable` | Cancel: job уже завершён (`succeeded`, `failed`, `dead`, `cancelled`) |
| 409 | `message_already_sent` | Chat: сообщение с этим `client_message_id` уже отправлено; в теле — `user_message_id` и `assistant_message_id` ([ADR-019](adr/0019-answer-generation-in-api-process.md)) |
| 409 | `generation_in_progress` | Chat: в диалоге ещё пишется ответ; в теле — `generation_run_id` ([ADR-039](adr/0039-background-answer-generation.md)) |
| 409 | `generation_finished` | Chat: ответ уже готов, его события больше не хранятся — клиент читает сообщения диалога ([ADR-039](adr/0039-background-answer-generation.md)) |
| 409 | `model_unavailable` | Chat: чат-модель ассистента или её провайдер отключены или удалены |
| 409 | `invalid_state` | Действие невозможно в текущем состоянии ресурса (например, вернуть `retired` profile в `active`) |
| 413 | `payload_too_large` | Превышен лимит размера (§8 п.6; upload — `UPLOAD_MAX_BYTES`) |
| 415 | `unsupported_media_type` | Формат вне списка MVP (§6); определяется по содержимому, не по имени и `Content-Type` |
| 422 | `validation_error` | Ошибка валидации DTO; список в `errors` |
| 422 | `invalid_query_parameter` | Неизвестный или повторённый query-параметр, неразрешённая сортировка, неверный `limit` или `cursor` (§1.6); причина — в `errors[].code` |
| 422 | `endpoint_not_allowed` | `base_url` провайдера не проходит сетевую политику инсталляции ([ADR-007](adr/0007-network-access-and-local-llm.md)); причина — в `errors[].code` поля `body.base_url` |
| 422 | `setting_exceeds_instance_policy` | Значение Application Settings шире, чем разрешает instance policy ([ADR-006](adr/0006-initial-setup-and-system-configuration.md)) |
| 429 | `rate_limited` | Превышен лимит; заголовок `Retry-After` (§8 п.5) |
| 429 | `usage_limit_reached` | Жёсткий месячный лимит расходов исчерпан ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §9); область — в `limit_scope`, без `Retry-After` |
| 500 | `internal_error` | Необработанная ошибка; без `detail`, подробности — в логе по `correlation_id` |
| 502 | `provider_error` | Ошибка AI provider / источника |
| 502 | `egress_denied` | Исходящее соединение заблокировано сетевой политикой во время выполнения (например, DNS указал на запрещённый адрес) ([ADR-007](adr/0007-network-access-and-local-llm.md)) |
| 503 | `service_unavailable` | Зависимость недоступна (БД, Redis) |
| 503 | `secrets_not_configured` | Операция сохраняет секрет, а key ring на сервере не настроен (`SECRETS_KEYRING_FILE`, [ADR-016](adr/0016-secret-encryption.md)) |
| 503 | `secret_unavailable` | Сохранённый секрет нельзя расшифровать текущим key ring (ключ удалён или запись повреждена); значение и `key_id` в ответ не попадают |
| 504 | `provider_timeout` | Timeout провайдера |

### 1.6 Pagination, фильтры, сортировка ([ADR-014](adr/0014-list-pagination.md), реализовано)

- Cursor (keyset) pagination: `?limit=25&cursor=<opaque>`; `limit` — 1…100, по умолчанию 25.
- Ответ списка:

  ```json
  { "items": [ ... ], "next_cursor": "eyJ...", "has_more": true }
  ```

- `cursor` непрозрачен для клиента (base64url JSON с позицией `(значение сортировки, id)`), привязан к сортировке:
  курсор другой сортировки, повреждённый или длиннее 1024 символов → `422 invalid_query_parameter`
  (`errors[].code = invalid_cursor`). Курсор только задаёт позицию: фильтры доступа всегда применяет сервер.
- Фильтры и сортировка — **только из allowlist** конкретного endpoint: `?status=invited&sort=-created_at`.
  Неизвестный или повторённый параметр, сортировка вне списка, `limit` вне диапазона → `422 invalid_query_parameter`
  (`errors[].field = query.<имя>`, `errors[].code` — `unknown_query_parameter`, `duplicate_query_parameter`,
  `invalid_sort`, `invalid_limit`, `invalid_cursor`). Значения никогда не подставляются в SQL напрямую; поиск `q`
  экранирует `%`, `_` и `\`.

### 1.7 Idempotency (§10)

Заголовок `Idempotency-Key` — **Вне 1.0**: сервер его не читает (CORS его пропускает, чтобы добавить поддержку в 1.x
без изменения клиентов). Повтор запроса после сбоя сети безопасен так:

| Операция | Повтор |
|---|---|
| `DELETE` ресурса | Первый — `204`; повтор — `404 not_found`: ресурса уже нет |
| `POST /data-sources/{id}/sync` | Пока sync в очереди или выполняется — `409 sync_in_progress` |
| `POST …/reindex` | Новый job; версия, уже обработанная с тем же профилем, завершается `skipped_already_processed` без новых chunks (SC-09), кроме версии, текст которой извлечён старой ревизией парсера: её оригинал разбирается заново (job со `stage: fetch`, [ADR-036](adr/0036-pdf-text-quality-and-reparsing.md)); лимит `expensive` |
| `POST /chat/stream` | `client_message_id` из запроса: тот же ID в диалоге → `409 message_already_sent` |
| `POST /documents` | Каждый upload создаёт новый документ: перед повтором клиент проверяет список документов KB |
| Создание с уникальным именем или email | Повтор → `409` с кодом занятости (`email_taken`, `…_name_taken`) |

### 1.8 Сквозные заголовки (§11)

| Заголовок | Направление | Назначение |
|---|---|---|
| `X-Request-ID` | in/out | Correlation ID; генерируется сервером, если не передан; возвращается всегда |
| `X-CSRF-Token` | in | CSRF для небезопасных методов |
| `Retry-After` | out | При 429/503 |

### 1.9 Шаблон описания endpoint (§10)

Для каждого endpoint при реализации документируются:

| Поле | Содержание |
|---|---|
| Назначение | Что делает |
| Permission | Ключ permission и/или уровень доступа к KB ([SECURITY_MODEL.md §3](SECURITY_MODEL.md#3-roles-и-permissions)) |
| Scope | `auth` (сессия пользователя) \| `public` |
| Schemas | Request / response DTO |
| Ошибки | Коды из §1.5 |
| Side effects | Создаваемые jobs, отзыв сессий, удаление данных |
| Повтор | Что даёт повтор запроса (§1.7) |
| Audit event | Имя события ([SECURITY_MODEL.md](SECURITY_MODEL.md), раздел 11 «Audit log») или «—» |
| Rate limits | Лимит или «общий» |

В таблицах ниже: **Scope** — `auth` (нужна сессия), `pub` (без аутентификации);
**Idem** — колонка зарезервирована для `Idempotency-Key` (**Вне 1.0**, §1.7), сейчас везде «—»; **RL** —
специальный rate limit (см. §5); «—» — нет.

---

## 2. Endpoints по группам (§10)

### 2.0 `setup` ([ADR-006](adr/0006-initial-setup-and-system-configuration.md), [ADR-028](adr/0028-setup-wizard-and-mail-settings.md)) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/setup/status` | Состояние первоначальной настройки | — | pub | — | — | — |
| POST | `/api/v1/setup/initialize` | **Deprecated** (ADR-028 §3): создать первого администратора одним запросом, без подтверждения email | bootstrap token | pub | — | `setup.completed` / `setup.initialize.rejected` | setup |
| POST | `/api/v1/setup/wizard` | Состояние мастера | bootstrap token | pub | — | `setup.step.rejected` | setup_wizard |
| PUT | `/api/v1/setup/organization` | Название организации | bootstrap token | pub | — | `setup.organization_set` | setup_wizard |
| PUT | `/api/v1/setup/mail` | Сохранить SMTP relay (пароль — в vault) | bootstrap token | pub | — | `setup.mail_saved` | setup_wizard |
| POST | `/api/v1/setup/mail/test` | Синхронное тестовое письмо; успех отмечает почту проверенной | bootstrap token | pub | — | `setup.mail_tested` | setup_wizard, mail_test |
| PUT | `/api/v1/setup/administrator` | Ожидающий администратор (email, имя, хэш пароля); письмо с кодом в очередь | bootstrap token | pub | — | `setup.administrator_set`, `setup.code_sent` | setup_wizard |
| POST | `/api/v1/setup/administrator/code` | Новый код (не чаще раза в 60 с) | bootstrap token | pub | — | `setup.code_sent` | setup_wizard |
| POST | `/api/v1/setup/complete` | Проверить код, создать администратора, выдать сессию | bootstrap token + код | pub | — | `setup.completed` (`via: wizard`) / `setup.code_rejected` | setup_wizard |

**`GET /setup/status` → `200`:** `{ "status": "uninitialized" | "initialized", "web_setup_enabled": true }`. Других
сведений (версии, конфигурация) не раскрывает.

**`POST /setup/initialize`**

```json
{
  "bootstrap_token": "…",
  "admin": { "email": "admin@example.com", "display_name": "Admin", "password": "…", "locale": "ru" }
}
```

- `201`: тело `Session` (как `POST /auth/login`) + cookie сессии. Пользователь получает роль Administrator (`admin`).
  Организация в БД не создаётся ([ADR-012](adr/0012-single-organization-deployment.md)).
- Ошибки: `409 setup_already_completed` (инсталляция инициализирована — в том числе для второго из двух
  одновременных запросов и при любом токене), `403 setup_token_invalid` (неверный, истёкший или погашенный токен),
  `403 csrf_failed` (неверный или отсутствующий `Origin`), `404 not_found` (режим `cli_only`), `422 validation_error`
  (поля, email, парольная политика — `errors[].code`: `invalid_email`, `invalid_display_name`,
  `password_too_short`, `password_too_long`, `password_matches_email`, `password_repetitive`), `429 rate_limited`, `503 service_unavailable` (Redis недоступен).
- Backend сам проверяет состояние в транзакции с блокировкой `instance_state`; статус, показанный frontend, роли не
  играет. Тело запроса не логируется.
- Повторное создание или восстановление администратора — только CLI на сервере
  (`python -m plummy.cli admin create`, `python -m plummy.cli admin reset-password`), не через API.
- **Deprecated** с 1.2 (ADR-025: удаление не раньше 2.0): администратор создаётся без подтверждения email.
  Frontend использует мастер.

**Мастер установки** ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md) §3). Каждый запрос несёт
`"bootstrap_token": "…"` в теле (не в URL); ответы `no-store`. CLI `python -m plummy.cli setup link` печатает
ссылку `{PUBLIC_URL}/setup#token=…` (фрагмент не уходит на сервер). Ответ шагов, кроме `complete`, —
`WizardState`:

```json
{
  "step": "organization" | "mail" | "administrator" | "verification",
  "organization_name": "Acme",
  "public_url": "https://kb.example.test",
  "secrets_configured": true,
  "mail": MailSettings,
  "mail_verified": true,
  "administrator": { "email": "owner@example.com", "display_name": "Owner", "locale": "ru" | null } | null,
  "code": { "delivery": "pending" | "sent" | "failed" | null, "expires_at": "…" | null,
            "attempts_left": 5, "resend_available_at": "…" | null }
}
```

- `step` — первый незавершённый шаг; к прежним можно вернуться. Порядок: организация → почта (сохранена и проверена
  тестовым письмом) → администратор → код. Любое изменение почты снимает отметку проверки.
- `PUT /setup/organization` — `{ "name": "…" }` (1–200 печатных символов после схлопывания пробелов).
- `PUT /setup/mail` — тело `MailSettingsInput` (§2.18) без `current_password`. При `SMTP_HOST` в конфигурации
  сервера → `409 mail_managed_by_server` (тестовое письмо при этом работает с настройками сервера).
- `POST /setup/mail/test` — `{ "send_to": "…", "locale": "ru" }` (`locale` необязателен: язык письма, выбранный
  на первом шаге мастера, [ADR-029](adr/0029-interface-localization.md) §6); ошибка relay → `502 mail_test_failed` с `reason` (`connection_failed`,
  `tls_failed`, `starttls_unavailable`, `auth_failed`, `rejected`, `egress_denied`) и `smtp_code`, если есть.
- `PUT /setup/administrator` — `{ "email", "display_name", "password", "locale" }` (та же политика, что у
  `initialize`; `locale` необязателен — язык, выбранный в мастере: на нём уходит письмо с кодом, и он становится
  `users.locale` администратора; формат — как у `PATCH /auth/me`, иначе `422 invalid_locale`); без
  проверенной почты → `409 setup_mail_not_verified`. Пользователь ещё не создаётся; код (6 цифр, 15 минут, 5 попыток)
  выпускает `worker-mail`, состояние доставки — в `code.delivery`. Новый email аннулирует выданный код.
- `POST /setup/administrator/code` — `{}` + токен; раньше 60 с после прошлого запроса → `429` с `Retry-After`; без
  ожидающего администратора → `409 setup_administrator_missing`.
- `POST /setup/complete` — `{ "code": "123456" }` → `201 Session` + cookie, как `initialize`. Неверный, просроченный
  или сгоревший код → `400 setup_code_invalid` с `attempts_left` (строка); каждая ошибка тратит попытку, пятая стирает
  код.
- Общие ошибки шагов: `403 setup_token_invalid`, `409 setup_already_completed`, `404 not_found` (`cli_only`),
  `422 validation_error`, `429 rate_limited`, `503` (Redis или очередь недоступны; `secrets_not_configured` без key
  ring при сохранении пароля relay).

### 2.1 `health`

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/health/live` | Процесс жив | — | pub | — | — | — |
| GET | `/api/v1/health/ready` | БД, Redis, storage, миграции применены, ключи всех сохранённых секретов есть в key ring | — | pub | — | — | — |

Ответ `ready` не раскрывает версии, хосты и тексты ошибок зависимостей: `{"status":"ready"}` или
`503 {"status":"not_ready","checks":{"database":"fail"}}`. Проверка `secrets` падает, если в БД есть секреты на
ключе, которого нет в key ring, или секреты есть, а key ring не настроен ([ADR-016](adr/0016-secret-encryption.md)).

### 2.2 `auth` ([ADR-013](adr/0013-auth-session-strategy.md))

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| POST | `/api/v1/auth/login` | Логин, установка cookie сессии — **реализовано** | — | pub | — | `auth.login.succeeded` / `auth.login.failed` | login |
| POST | `/api/v1/auth/logout` | Отзыв текущей сессии — **реализовано** | — | pub | — | `auth.logout` | — |
| GET | `/api/v1/auth/me` | Текущий пользователь, роли, эффективные permissions, сессия, CSRF-токен — **реализовано** | сессия | auth | — | — | — |
| PATCH | `/api/v1/auth/me` | Свои настройки: язык интерфейса ([ADR-029](adr/0029-interface-localization.md)) — **реализовано** | сессия | auth | — | — | general |
| GET | `/api/v1/auth/sessions` | Мои активные сессии — **реализовано** | сессия | auth | — | — | — |
| DELETE | `/api/v1/auth/sessions/{session_id}` | Отозвать свою сессию — **реализовано** | сессия | auth | — | `auth.session.revoked` | — |
| POST | `/api/v1/auth/password/change` | Смена пароля; отзыв всех сессий и новая сессия — **реализовано** | сессия | auth | — | `auth.password.changed` | login |
| POST | `/api/v1/auth/activate` | Активация учётной записи по одноразовой ссылке ([ADR-015](adr/0015-user-activation-links.md)) — **реализовано** | activation token | pub | — | `user.activated` / `user.activation.rejected` | activation |
| GET | `/api/v1/auth/oidc/config` | Есть ли вход через IdP и подпись кнопки ([ADR-026](adr/0026-oidc-single-sign-on.md)) — **реализовано** | — | pub | — | — | general |
| GET | `/api/v1/auth/oidc/start` | `302` на IdP: `state`, `nonce`, PKCE, cookie привязки — **реализовано** | — | pub | — | — | oidc |
| GET | `/api/v1/auth/oidc/callback` | Обмен кода, проверка ID token, сессия; `302` в приложение — **реализовано** | `state` + cookie привязки | pub | — | `auth.login.succeeded` / `auth.login.failed`, `user.identity.linked`, `user.created` | oidc |
| POST | `/api/v1/auth/password/reset-request` | Письмо со ссылкой сброса пароля ([ADR-027](adr/0027-password-reset-by-email.md)) — **реализовано** | — | pub | — | `auth.password.reset_requested` (пишет worker) | login + 3/час на email |
| POST | `/api/v1/auth/password/reset` | Новый пароль по одноразовой ссылке; отзыв всех сессий — **реализовано** | reset token | pub | — | `auth.password.reset` | activation |

Первоначальная настройка вынесена в группу `setup` (§2.0). Endpoint `/auth/refresh` не существует (ADR-013).
Автоматической регистрации нет.

**DTO `Session`** — ответ `POST /auth/login` (`200`), `POST /setup/initialize` (`201`) и `GET /auth/me` (`200`):

```json
{
  "user": { "id": "…", "email": "user@example.com", "display_name": "User", "locale": "ru" },
  "roles": ["member"],
  "permissions": ["chat.use"],
  "session": { "expires_at": "2026-11-24T12:00:00Z", "idle_expires_at": "2026-11-18T12:00:00Z" },
  "csrf_token": "…"
}
```

`user.locale` — язык интерфейса, выбранный пользователем (`en`, `ru`, …), или `null`, если не выбран
([ADR-029](adr/0029-interface-localization.md)). `csrf_token` передаётся в `X-CSRF-Token` с небезопасными
методами; хранится только в памяти страницы.
Все ответы группы — `Cache-Control: no-store`.

**`POST /auth/login`**

- Request: `{ "email": "user@example.com", "password": "..." }` (неизвестные поля → `422`).
- `200`: `Session` + `Set-Cookie: __Host-pk_session=…; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=…`
  (атрибуты — SECURITY_MODEL.md §4.3). Сессия из прежней cookie отзывается.
- Ошибки: `401 invalid_credentials` (одинаково для неизвестного email, неверного пароля, отключённого или удалённого
  пользователя), `403 csrf_failed` (`Origin`), `422`, `429 rate_limited` + `Retry-After`, `503 service_unavailable`.

**`POST /auth/logout`** — `204` и удаление cookie. С действующей сессией требует `X-CSRF-Token` (иначе
`403 csrf_failed`) и отзывает её; без сессии (нет cookie, истекла, отозвана) — идемпотентно `204`.

**`GET /auth/me`** — `200 Session`; `401 unauthenticated` (нет cookie, сессия не найдена или истекла, пользователь
неактивен), `401 session_revoked` (сессия отозвана). При `401` cookie удаляется.

**`PATCH /auth/me`** ([ADR-029](adr/0029-interface-localization.md)) — `{ "locale": "ru" | null }`; меняются
только переданные поля, `null` сбрасывает выбор, неизвестные поля (`email`, `display_name`, `roles`, …) → `422`.
`200 Session` с тем же CSRF-токеном. `locale` — тег BCP 47 «язык[-Письменность][-РЕГИОН]» (`en`, `pt-BR`, `zh-Hant`); другой формат →
`422 validation_error` (`body.locale`, `errors[].code = invalid_locale` или ошибка типа). Сервер проверяет формат,
а не наличие перевода: неизвестный язык frontend заменяет запасным. Меняет только запись пользователя сессии;
требует `X-CSRF-Token` и доверенный `Origin`; в audit не пишется (личная настройка).

Тексты ошибок (`title`, `detail`, `errors[].message`) сервер не переводит: они на английском для журналов и
интеграторов, интерфейс показывает переведённый текст по `code` и `errors[].code` (ADR-029 §5).

**`GET /auth/sessions`** — `200 { "items": [SessionItem] }`, только действующие сессии текущего пользователя,
сначала последние использованные. `SessionItem`: `id`, `created_at`, `last_seen_at`, `expires_at`, `user_agent`,
`ip_address`, `current` (сессия этого запроса). Хэши токенов не возвращаются.

**`DELETE /auth/sessions/{session_id}`** — `204`. Чужая, отозванная или несуществующая сессия → одинаковый
`404 not_found`. Отзыв текущей сессии удаляет cookie (это выход).

**`POST /auth/password/change`** — `{ "current_password": "…", "new_password": "…" }`. Проверка текущего пароля идёт
через лимиты `login` (неудача считается неудачной попыткой входа). `200 Session` + новая cookie: все сессии
пользователя отзываются (`password_change`), этому браузеру выдаётся новая сессия и новый CSRF-токен. Ошибки:
`422` с `errors[].code` — `invalid_current_password` (поле `body.current_password`), `password_unchanged` или
правило политики паролей (поле `body.new_password`); `403 csrf_failed`; `429 rate_limited`.

**`POST /auth/activate`** — публичный: `{ "token": "…", "password": "…" }`; токен — из фрагмента ссылки
`{PUBLIC_URL}/activate#token=…`. `200 Session` + cookie (как login). Неверный, истёкший, использованный токен или
пользователь, который уже не `invited`, → одинаковый `400 activation_token_invalid`. Пароль, нарушающий политику, →
`422` (`body.password`), ссылка остаётся действующей. Лимит `activation`; требуется доверенный `Origin`.

**Сброс пароля по почте ([ADR-027](adr/0027-password-reset-by-email.md), реализовано).** Оба маршрута публичные,
требуют доверенный `Origin`; почта не настроена (`SMTP_HOST`, `SMTP_FROM`, `PUBLIC_URL`) — `404 not_found`;
`PASSWORD_LOGIN_ENABLED=false` — `403 password_login_disabled` (до любой проверки).

- `POST /auth/password/reset-request` — `{ "email": "…" }` (неизвестные поля → `422`). **`202` с пустым телом для
  любого email правильного формата** — существующего, несуществующего, отключённого, приглашённого или входящего
  только через IdP: учётную запись проверяет worker (очередь `mail`), письмо получает только активный пользователь
  с паролем. Ошибки: `422` (`invalid_email`), `403 csrf_failed`, `429 rate_limited` + `Retry-After`,
  `503 service_unavailable` (Redis или брокер недоступен).
- Письмо — plain text со ссылкой `{PUBLIC_URL}/reset-password#token=…`; ссылка одноразовая, действует 30 минут,
  новый запрос заменяет прежнюю, смена пароля после выдачи ссылки её аннулирует; повтор в течение 60 секунд письма
  не отправляет.
- `POST /auth/password/reset` — `{ "token": "…", "password": "…" }`. `204` без тела и без cookie: пароль
  установлен, все сессии пользователя отозваны (причина `password_reset`), пользователь входит заново. Неверный,
  истёкший, использованный или заменённый токен, неподходящий пользователь → одинаковый
  `400 password_reset_token_invalid`. Пароль, нарушающий политику, → `422` (`body.password`), ссылка остаётся
  действующей. `429`, `403 csrf_failed`.

**OIDC ([ADR-026](adr/0026-oidc-single-sign-on.md), реализовано).**

- `GET /auth/oidc/config` — `200 { "enabled": true, "display_name": "Acme SSO", "password_login_enabled": true,
  "password_reset_enabled": true }`; без настройки IdP — `enabled: false`. Страница входа показывает кнопку,
  форму пароля и ссылку «Forgot password?» (почта настроена и вход по паролю включён, ADR-027) по этим полям.
- `GET /auth/oidc/start?return_to=/chat` — `302` на `authorization_endpoint` IdP и cookie `__Host-pk_oidc`
  (dev — `pk_oidc`; `HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=600`). `return_to` — только путь приложения
  из фиксированного списка (`/`, `/chat`, `/assistants`, `/knowledge-bases`, `/account`), иначе `/`. OIDC не
  настроен — `404 not_found`; Redis недоступен — `503`; IdP недоступен — `302` на `/login?error=oidc_failed` без
  cookie привязки.
- `GET /auth/oidc/callback?code=…&state=…` — успех: `302` на сохранённый путь, cookie сессии (как `POST
  /auth/login`, прежняя сессия отзывается как `superseded`), cookie привязки удаляется. Отказ: `302` на
  `/login?error=<код>`, где код — `oidc_failed` (неверный или повторный `state`, нет cookie привязки, ошибка обмена
  или проверки ID token), `oidc_denied` (пользователь отказал у IdP), `oidc_not_linked` (нет пользователя в режиме
  `link_only` или домен вне списка), `oidc_email_unverified`, `oidc_user_disabled`. Тело ответа не содержит
  токенов и описаний ошибок IdP.
- `PASSWORD_LOGIN_ENABLED=false`: `POST /auth/login` и `POST /auth/activate` — `403 password_login_disabled` (до
  проверки пароля или ссылки); `POST /users` создаёт `invited` пользователя с `"activation": null` (он входит через
  IdP), `POST /users/{id}/activation` — `403 password_login_disabled`. `POST /auth/password/change` у
  пользователя без пароля — `409 password_not_set`. `SessionItem` содержит `auth_method` (`password` | `oidc`).

### 2.3 `settings` — Application Settings ([ADR-006](adr/0006-initial-setup-and-system-configuration.md), [ADR-012](adr/0012-single-organization-deployment.md))

Группы `organizations` нет: инсталляция принадлежит одной организации (ADR-012).

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/settings` | **Вне 1.0.** Application Settings: заданные и effective значения, instance-границы | `settings.manage` | auth | — | — | — |
| PATCH | `/api/v1/settings` | **Вне 1.0.** Изменить Application Settings в пределах instance policy | `settings.manage` | auth | — | `settings.updated` | — |

**`PATCH /settings`** ([ADR-006](adr/0006-initial-setup-and-system-configuration.md)): тело — частичный
`ApplicationSettingsV1`; неизвестные поля → `422`; значение шире instance policy →
`422 setting_exceeds_instance_policy`. Ответ:

```json
{
  "settings_version": 1,
  "values":    { "chat_retention_days": 90, "max_output_tokens_cap": 2048 },
  "effective": { "chat_retention_days": 90, "max_output_tokens_cap": 2048 },
  "instance_limits": { "chat_retention_days": { "max": 365 }, "max_output_tokens_cap": { "max": 4096 } }
}
```

### 2.4 `users` (реализовано)

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/users` | Список: фильтры `status`, `group_id`, `q`; сортировка `email` (по умолчанию), `-email`, `created_at`, `-created_at` | `users.read` | auth | — | — | — |
| POST | `/api/v1/users` | Создать пользователя `invited` и получить одноразовую ссылку активации ([ADR-015](adr/0015-user-activation-links.md)) | `users.manage` (+ `roles.assign`, если переданы `roles`) | auth | — | `user.created` | — |
| GET | `/api/v1/users/{id}` | Карточка: прямые роли и группы | `users.read` | auth | — | — | — |
| PATCH | `/api/v1/users/{id}` | Имя, email, статус `active`/`disabled` (`disabled` → отзыв всех сессий) | `users.manage` | auth | — | `user.updated`, `user.disabled` | — |
| DELETE | `/api/v1/users/{id}` | Soft delete; отзыв сессий, удаление из групп и ролей, email освобождается | `users.manage` | auth | — | `user.deleted` | — |
| PUT | `/api/v1/users/{id}/roles` | Заменить набор прямых ролей | `roles.assign` | auth | — | `role.assigned`, `role.revoked` | — |
| POST | `/api/v1/users/{id}/sessions/revoke` | Отозвать все сессии пользователя → `{ "revoked": N }` | `users.manage` | auth | — | `auth.session.revoked_by_admin` | — |
| GET | `/api/v1/users/{id}/identities` | Связанные личности IdP: `{ "items": [{ id, issuer, email, created_at, last_login_at }] }`, subject не выводится; удалённый пользователь — `404` ([ADR-026](adr/0026-oidc-single-sign-on.md) §4) | `users.read` | auth | — | — | — |
| DELETE | `/api/v1/users/{id}/identities/{identity_id}` | Отвязать личность (`204`); OIDC-сессии пользователя отзываются с причиной `identity_unlinked`, парольные остаются; личность другого пользователя — `404`. Следующий вход через IdP снова свяжет учётную запись по подтверждённому email: отвязка исправляет связь, а блокирует — отключение пользователя | `users.manage` | auth | — | `user.identity.unlinked` | — |
| POST | `/api/v1/users/{id}/activation` | Новая ссылка активации (только `invited`); прежняя перестаёт действовать | `users.manage` | auth | — | `user.activation.reissued` | — |
| POST | `/api/v1/users/{id}/invitation` | Отправить новую ссылку активации письмом (только `invited`) → `202` без тела; ссылку выпускает `worker-mail`, прежняя перестаёт действовать ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md) §5) | `users.manage` | auth | — | `user.activation.reissued` (`by_email: true`) | — |

**DTO `User`**: `id`, `email`, `display_name`, `status` (`active` / `invited` / `disabled`), `roles` (прямые роли),
`created_at`, `last_login_at`; карточка дополнительно содержит `groups: [{ id, name }]`. Пароли, хэши и токены в
ответах отсутствуют. `has_password` — `true`, если задан пароль (`false` — вход только через IdP); subject IdP в
`User` не выводится.

**`POST /users`** — `{ "email": "…", "display_name": "…", "roles": ["member"] }` (неизвестные поля, в том числе
`password`, → `422`). `201 { "user": User, "activation": { "url": "…/activate#token=…", "expires_at": "…" } }`;
при `PASSWORD_LOGIN_ENABLED=false` — `"activation": null` ([ADR-026](adr/0026-oidc-single-sign-on.md) §6).
`"send_invitation": true` (ADR-028 §5) отправляет ссылку письмом: `"activation": null, "invitation_queued": true`;
без настроенной почты — `409 mail_not_configured` (пользователь не создаётся). `invitation_queued` в остальных
случаях — `false`.
Ссылка показывается один раз и действует 72 часа. Idempotency-Key не нужен: повтор даёт `409 email_taken`
(email уникален среди неудалённых пользователей, без учёта регистра). Ошибки: `422` (`invalid_email`,
`invalid_display_name`, `unknown_role`), `403 permission_denied`.

**`PATCH /users/{id}`** — `{ "display_name"?: "…", "email"?: "…", "status"?: "active" | "disabled" }`, любое
подмножество полей → `200 User`. `email` нормализуется так же, как при создании; адрес другого неудалённого
пользователя (без учёта регистра) → `409 email_taken`, неверный → `422 invalid_email`. Пользователь входит по новому
адресу; его сессии, ссылка активации (`invited`) и связанные личности IdP (связь по `iss`/`sub`, ADR-026) не
меняются, неиспользованная ссылка сброса пароля (ADR-027) удаляется: она отправлена на прежний адрес. Если личность
IdP ещё не связана, первый вход через IdP свяжет её по новому адресу. Аудит `user.updated` с
`fields` (например, `email`), без самих адресов. Тот же email (с учётом нормализации) ничего не меняет. При
настроенной почте на прежний адрес уходит уведомление без ссылок (ADR-028 §5).

**Инварианты:** в инсталляции всегда есть хотя бы один активный администратор — снятие роли `admin`, отключение и
удаление, которые нарушили бы это, → `409 last_administrator` (изменения сериализуются блокировкой строки роли
`admin`). Администратор не может отключить или удалить себя (`409 cannot_modify_self`). Статус `invited` нельзя
задать через `PATCH`; `invited` → `active` только через активацию (`409 invalid_user_state`). Включение
отключённого пользователя, который не активировался, возвращает его в `invited`. Восстановление доступа без
администратора — только CLI на сервере.

### 2.5 `groups` (реализовано)

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/groups` | Список с `member_count`: фильтр `q`; сортировка `name` (по умолчанию), `-name`, `created_at`, `-created_at` | `groups.read` | auth | — | — | — |
| POST | `/api/v1/groups` | Создать | `groups.manage` | auth | — | `group.created` | — |
| GET | `/api/v1/groups/{id}` | Карточка с участниками и ролями | `groups.read` | auth | — | — | — |
| PATCH | `/api/v1/groups/{id}` | Имя, описание (`description: null` очищает) | `groups.manage` | auth | — | `group.updated` | — |
| DELETE | `/api/v1/groups/{id}` | Soft delete: участники и роли группы снимаются (позже — и доступы к KB); имя освобождается | `groups.manage` | auth | — | `group.deleted` | — |
| PUT | `/api/v1/groups/{id}/members` | Заменить состав | `groups.manage` | auth | — | `group.members.changed` | — |
| PUT | `/api/v1/groups/{id}/roles` | Заменить роли группы | `roles.assign` | auth | — | `role.assigned`, `role.revoked` | — |

Имя группы — 1–100 символов, уникально среди неудалённых групп без учёта регистра (`409 group_name_taken`);
описание — до 500 символов. `PUT …/members` принимает `{ "user_ids": [...] }` (до 1000); несуществующие или
удалённые пользователи → `422 unknown_user`. Роль `admin` группе не назначается (`422 role_not_assignable_to_group`):
администратор назначается только напрямую. Эффективные permissions пользователя = прямые роли ∪ роли его групп;
вычисляются на каждом запросе, поэтому изменения действуют со следующего запроса участников.

### 2.6 `roles` (чтение реализовано)

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/roles` | `{ items: [{ key, name, description, is_system, permissions }] }` | `roles.read` | auth | — | — | — |
| GET | `/api/v1/roles/permissions` | `{ items: [{ key, description }] }` | `roles.read` | auth | — | — | — |
| POST / PATCH / DELETE | `/api/v1/roles[/{id}]` | **Вне 1.0.** Пользовательские роли | `roles.manage` | auth | — | `role.created/updated/deleted` | — |

Системные роли (§2) неизменяемы.

### 2.7 `providers` (§5) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/providers` | Список (cursor, `sort`: `name`, `-name`, `created_at`, `-created_at`) | `providers.read` | auth | — | — | — |
| POST | `/api/v1/providers` | Создать (секрет шифруется до записи, [ADR-016](adr/0016-secret-encryption.md)) | `providers.manage` | auth | — | `provider.created` | — |
| GET | `/api/v1/providers/{id}` | Карточка без секрета | `providers.read` | auth | — | — | — |
| PATCH | `/api/v1/providers/{id}` | Изменить; замена или удаление секрета | `providers.manage` | auth | — | `provider.updated`, `provider.secret.rotated` | — |
| DELETE | `/api/v1/providers/{id}` | Мягкое удаление вместе с ключом и моделями; `409 provider_in_use`, пока есть embedding profile | `providers.manage` | auth | — | `provider.deleted` | — |
| POST | `/api/v1/providers/{id}/test` | Connection test (§5) | `providers.manage` | auth | — | `provider.tested` | provider_test |
| GET | `/api/v1/providers/{id}/models` | Модели (`model_configs`), без пагинации | `providers.read` | auth | — | — | — |
| POST | `/api/v1/providers/{id}/models` | Добавить model ID | `providers.manage` | auth | — | `model.created` | — |
| PATCH / DELETE | `/api/v1/providers/{id}/models/{config_id}` | Изменить / удалить; `config_id` — UUID записи `model_configs`, не model ID провайдера | `providers.manage` | auth | — | `model.updated` / `model.deleted` | — |

**Секреты — write-only** ([ADR-016](adr/0016-secret-encryption.md)): `api_key` принимается, но никогда не
возвращается, не логируется и не пишется в audit.

```json
// POST /api/v1/providers
{
  "name": "OpenAI prod",
  "provider_type": "openai",            // openai | anthropic | ollama | openai_compatible; не меняется (local_bge_m3 — только §2.22)
  "base_url": null,                     // null → адрес по умолчанию (openai, anthropic)
  "api_key": "sk-…",                    // write-only
  "settings": { "timeout_seconds": 60 }, // 1–600, по умолчанию 60
  "enabled": true
}
// 201
{
  "id": "…",
  "name": "OpenAI prod",
  "provider_type": "openai",
  "base_url": "https://api.openai.com/v1",
  "has_secret": true,
  "secret_hint": "••••a1b2",            // последние 4 символа ключа длиной ≥ 16, иначе null
  "enabled": true,
  "settings": { "timeout_seconds": 60 },
  "last_test": null,                    // или { "status": "ok"|"failed", "tested_at": "…", "error_code": "…"|null }
  "created_at": "2026-11-17T12:00:00Z",
  "updated_at": "2026-11-17T12:00:00Z"
}
```

Правила:

- `api_key` обязателен для `openai` и `anthropic` (`422`, `errors[].code = secret_required`); для `ollama` и
  `openai_compatible` — необязателен. `base_url` обязателен для `ollama` и `openai_compatible`
  (`base_url_required`); неверный URL — `invalid_url`. Без настроенного key ring сохранение ключа →
  `503 secrets_not_configured`.
- `PATCH`: поле `api_key` отсутствует → секрет не меняется; строка → замена (новый шифртекст, audit
  `provider.secret.rotated` с `change = replaced | added`); `null` → удаление (`change = removed`; для типов,
  которым ключ обязателен, — `422 secret_required`). Смена `base_url` или ключа сбрасывает `last_test`.
- `base_url` проверяется сетевой политикой инсталляции ([ADR-007](adr/0007-network-access-and-local-llm.md)) при
  создании и изменении: статическая проверка URL и одно разрешение DNS (назначение `llm`, для типов с embeddings —
  также `embedding`). Отказ → `422 endpoint_not_allowed`, причина (`scheme_not_allowed`, `address_not_allowed`,
  `address_never_allowed`, `invalid_url`) — в
  `errors[].code` поля `body.base_url`. При каждом подключении адрес проверяется снова (`egress_denied`).
- Облачные и локальные провайдеры (Ollama, локальный OpenAI-compatible) создаются одинаково; локальный адрес работает,
  только если владелец инсталляции добавил его в allowlist.
- Имя уникально без учёта регистра среди неудалённых провайдеров (`409 provider_name_taken`); model ID уникален в
  пределах провайдера (`409 model_id_taken`) и не меняется — для другой модели создаётся новая запись.

**Connection test** возвращает `200` и при неудаче: результат сохраняется в `last_test` и пишется в audit
`provider.tested` (`outcome` success/failure, код ошибки, время ответа). Ответ провайдера и его тексты ошибок клиенту
не передаются, только типизированный код и фиксированное сообщение. Сетевые вызовы выполняются вне транзакции БД.

```json
// 200
{ "status": "ok", "latency_ms": 412, "tested_at": "2026-11-17T12:00:00Z", "models": ["gpt-…"], "error": null }
// 200
{ "status": "failed", "latency_ms": 3, "tested_at": "…", "models": [],
  "error": { "code": "egress_denied", "message": "Endpoint is not allowed by instance network policy." } }
```

Коды `error.code`: `egress_denied`, `provider_auth_failed`, `provider_rate_limited`, `provider_timeout`,
`provider_unavailable`, `provider_bad_request`, `provider_model_not_found`, `provider_content_filtered`,
`provider_invalid_response`, `provider_cancelled`.

**Billing API провайдера** ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §6) — фактически начисленные суммы
по admin-ключу. Только `openai` и `anthropic`; для остальных типов `PUT` и `sync` → `409 billing_not_supported`.

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/providers/{id}/billing` | Настройки и состояние синхронизации, без ключа | `providers.read` | auth | — | — | — |
| PUT | `/api/v1/providers/{id}/billing` | Задать admin-ключ, scope, вкл./выкл. | `providers.manage` | auth | — | `provider.billing.key_set` (`change = added`, `replaced`), `provider.billing.updated` (`fields`) | — |
| DELETE | `/api/v1/providers/{id}/billing` | Удалить ключ и настройки (`204`, идемпотентно); прочитанные суммы остаются | `providers.manage` | auth | — | `provider.billing.removed` | — |
| POST | `/api/v1/providers/{id}/billing/test` | Проверить ключ на одном дне | `providers.manage` | auth | — | — | provider_test |
| POST | `/api/v1/providers/{id}/billing/sync` | Синхронизировать сейчас → `202 {"status": "queued"}` | `providers.manage` | auth | — | `provider.billing.synced` (по итогу, `actor_type = worker`, без сумм) | billing_sync |

```json
// GET/PUT 200 — ключ write-only: только key_configured
{ "provider_id": "…", "supported": true, "configured": true, "key_configured": true, "enabled": true,
  "scope_filter": "proj_abc", "scope": "project:proj_abc", "last_sync_at": "2026-12-05T12:00:00Z",
  "last_sync_status": "ok", "last_error_code": null, "consecutive_failures": 0,
  "data_complete_until": "2026-12-05T00:00:00Z" }
// PUT body: все поля необязательны; admin_key обязателен при первом PUT (422, errors[].code = secret_required)
{ "admin_key": "sk-admin-…", "scope_filter": "proj_abc", "enabled": true }
// POST …/billing/test 200
{ "status": "failed", "latency_ms": 120, "tested_at": "…", "error_code": "billing_forbidden" }
```

- `scope_filter` — OpenAI `project_id` или Anthropic `workspace_id` (буквы, цифры, `_`, `-`; до 200 символов);
  `null` — вся организация у провайдера (`scope = organization`). Смена scope удаляет прочитанные строки старого
  scope; смена ключа или scope сбрасывает состояние синхронизации.
- Ключ уходит только на официальный хост (`api.openai.com`, `api.anthropic.com`) по назначению `billing`, не на
  `base_url`; редиректы не выполняются. Без key ring → `503 secrets_not_configured`.
- `sync` ставит задачу в очередь `connectors`; не чаще раза в 5 минут на провайдера (`429 rate_limited`); без ключа
  или при `enabled = false` → `409 billing_not_configured`. `test` — лимит `provider_test`. Расписание: раз в час
  (окно 3 дня, Anthropic — 8). Синхронизация перезаписывает дни окна целиком.
- Коды `last_error_code` и `error_code`: `billing_key_invalid`, `billing_forbidden`, `billing_rate_limited`,
  `billing_unavailable`, `billing_invalid_response`, `egress_denied`, `billing_not_supported`,
  `secret_unavailable`. Ответ провайдера клиенту не передаётся.

### 2.8 `embedding-profiles` (§5, §9) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/embedding-profiles` | Список (cursor, `sort` как у providers) | `providers.read` | auth | — | — | — |
| POST | `/api/v1/embedding-profiles` | Создать (provider, model ID, dimensions, metric, normalize) | `providers.manage` | auth | — | `embedding_profile.created` | — |
| GET | `/api/v1/embedding-profiles/{id}` | Карточка | `providers.read` | auth | — | — | — |
| PATCH | `/api/v1/embedding-profiles/{id}` | Только `name`, `status`; изменение provider/модели/размерности/метрики/normalize → `409 reindex_required` | `providers.manage` | auth | — | `embedding_profile.updated` | — |
| POST | `/api/v1/embedding-profiles/{id}/test` | Тестовый embedding, проверка размерности | `providers.manage` | auth | — | — | provider_test |
| GET | `/api/v1/embedding-profiles/{id}/vectors` | Сколько векторов хранится и кто использует профиль | `providers.read` | auth | — | — | — |
| DELETE | `/api/v1/embedding-profiles/{id}/vectors` | Удалить векторы профиля, который никто не использует, в фоне → `202` | `providers.manage` | auth | — | `embedding_profile.vectors_deleted` | — |

- `provider_id` должен указывать на существующего провайдера (`422`, `errors[].code = unknown_provider`) с
  embeddings API: `openai`, `ollama`, `openai_compatible` (у `anthropic` — `capability_not_supported`).
- `dimensions` 1–4000 (предел HNSW-индекса, [ADR-017](adr/0017-vector-storage.md)), `distance_metric`: `cosine` (по умолчанию) | `inner_product` | `l2`.
- `status`: `active` → `deprecated` → `retired`; из `retired` вернуться нельзя (`409 invalid_state`). Имя уникально
  без учёта регистра (`409 embedding_profile_name_taken`).
- Тест отвечает `200`: `{ "status", "latency_ms", "tested_at", "expected_dimensions", "actual_dimensions", "error" }`;
  несовпадение размерности — `error.code = dimension_mismatch`.
- `…/vectors` ([ADR-042](adr/0042-switching-embedding-profile.md) §4) отвечает
  `{vectors, knowledge_bases, running_migrations, deletable}`. После перевода баз знаний на другой профиль прежние
  векторы остаются для отката; `DELETE` убирает их и HNSW-индекс, но не профиль, документы и chunks. Пока профиль
  используется — `409 embedding_profile_in_use`; фоновая задача проверяет это снова перед каждой порцией.

### 2.9 `data-sources` (§7) — реализованы list, create, get, patch, delete, OAuth, disconnect, validate, browse и sync

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/data-sources` | Список, статусы sync (`?knowledge_base_id=` — источники одной KB) | `data_sources.read` | auth | — | — | — |
| POST | `/api/v1/data-sources` | Создать внешний источник (`google_drive` \| `microsoft_365` \| `yandex_disk`); `upload` через API не создаётся | `data_sources.manage` | auth | — | `data_source.created` | — |
| GET | `/api/v1/data-sources/{id}` | Карточка: статус, `granted_scopes`, последний sync | `data_sources.read` | auth | — | — | — |
| PATCH | `/api/v1/data-sources/{id}` | Выбранная папка/site/library, расписание | `data_sources.manage` | auth | — | `data_source.updated` | — |
| DELETE | `/api/v1/data-sources/{id}` | Удалить источник и его документы по lifecycle | `data_sources.manage` | auth | — | `data_source.deleted` | — |
| POST | `/api/v1/data-sources/{id}/oauth/start` | Начать OAuth (state + PKCE), вернуть `authorization_url` и способ завершения `completion` | `data_sources.manage` | auth | — | `data_source.oauth.started` | — |
| POST | `/api/v1/data-sources/{id}/oauth/code` | Завершить OAuth кодом, который провайдер показал пользователю (`completion = code`, Яндекс) | `data_sources.manage` | auth | — | `data_source.connected` / `data_source.oauth.failed` | — |
| GET | `/api/v1/data-sources/oauth/callback` | Callback провайдера: проверка `state`, обмен кода, шифрование refresh token, redirect в UI | state | pub* | — | `data_source.connected` / `data_source.oauth.failed` | — |
| POST | `/api/v1/data-sources/{id}/validate` | `validate_connection` (§7) | `data_sources.manage` | auth | — | — | provider_test |
| GET | `/api/v1/data-sources/{id}/browse` | Folder/site/drive/library picker (`?parent_id=`) | `data_sources.manage` | auth | — | — | general |
| POST | `/api/v1/data-sources/{id}/sync` | Ручной запуск sync (`mode`: `incremental` \| `reconciliation`) | `data_sources.sync` | auth | — | `sync.requested` | sync |
| POST | `/api/v1/data-sources/{id}/disconnect` | Revoke у провайдера + удаление credentials | `data_sources.manage` | auth | — | `data_source.disconnected` | — |

\* Callback не имеет сессионного контекста API в обычном смысле: пользователь восстанавливается из
серверного состояния, связанного с одноразовым `state`, и сверяются с текущей сессией браузера.

Document Source типа `upload` создаётся и удаляется вместе с KB ([ADR-008](adr/0008-unified-document-ingestion.md)):
`POST` с `type = upload` → `422`; `DELETE`/`disconnect`/`sync`/`oauth` для него → `409 conflict`. В списке он
виден с `owner_knowledge_base_id`.

Уточнения [ADR-020](adr/0020-google-drive-connector.md): `POST` принимает `{type, name, knowledge_base_id}` и требует
ещё доступ `manage` к KB (источник принадлежит одной KB); видимость источника — `data_sources.read` + доступ `read` к его
KB, иначе `404`; без OAuth client (конфигурация сервера или «Настройки → Внешние источники», §2.20) —
`409 connector_not_configured`; второй sync при активном —
`409 sync_in_progress`; callback всегда отвечает `303` на `/knowledge-bases/{kb_id}?source={id}&oauth=connected|failed`.

Карточка источника (`GET`, ответы `POST`/`PATCH`, элементы списка с cursor-пагинацией
[ADR-014](adr/0014-list-pagination.md)):

```json
{
  "id": "…", "type": "google_drive", "name": "Отдел продаж", "status": "paused",
  "knowledge_base_id": "…", "owner_knowledge_base_id": null,
  "folder": null,
  "sync": { "interval_minutes": 15, "next_sync_at": null, "last_sync_at": null, "last_reconciled_at": null,
            "last_status": null, "last_error": null },
  "credentials": { "status": "valid", "account_label": "Drive Bot <drive-bot@example.com>",
                   "granted_scopes": ["https://www.googleapis.com/auth/drive.readonly"],
                   "connected_at": "…", "last_refreshed_at": null },
  "created_at": "…", "updated_at": "…"
}
```

- `POST` — `{type, name, knowledge_base_id, sync_interval_minutes?}` (по умолчанию 15, для `yandex_disk` — 60, `null` — только ручной
  sync, иначе 5–1440); `PATCH` — `name`, `sync_interval_minutes` (переданные поля; `null` отключает расписание).
  Для `upload` `PATCH`/`DELETE`/`oauth/start`/`disconnect` → `409 upload_source_managed_by_kb`.
- `status` — `paused` без папки или без подключения, `active` при валидных credentials и выбранной папке,
  `error` при отозванном доступе (`sync.last_error = connector_auth_revoked`, credentials `revoked`) — до повторного
  подключения.
- `PATCH {"folder_id": "…"}` проверяет папку у провайдера свежим access token (существует, это папка или корень
  shared drive, не в корзине) и сохраняет `folder = {id, name}`; ошибки поля `folder_id`: `invalid_folder_id`,
  `folder_not_found`, `not_a_folder`; без подключения — `409 source_not_connected`. `folder_id: null` снимает папку
  (`paused`). Смена папки сбрасывает курсор: следующая синхронизация — полный обход.
- `GET …/browse?parent_id=&cursor=` → `200 {"items": [{"id", "name", "kind"}], "next_cursor", "has_more"}`,
  `kind` — `folder`, `shared_drive` (Google) или `site`, `drive` (Microsoft 365): без `parent_id` — shared drives
  (первые 100), свои папки и папки, расшаренные учётной записи. Ошибки query: `invalid_folder_id`,
  `folder_not_found`, `invalid_cursor`.
- `POST …/validate` → `200 {"status": "ok" | "failed", "checked_at", "error_code", "account_label",
  "folder_accessible"}`: обновляет токен, читает учётную запись и проверяет папку; сбой провайдера возвращается как
  `failed` с кодом, не ошибкой HTTP. Лимит `provider_test`.
- Сбой провайдера в `browse`/`PATCH` — `502` с кодом коннектора (`connector_unavailable`, `connector_rate_limited`,
  `connector_quota_exceeded`, `connector_invalid_response`, `egress_denied`, …); отказ grant —
  `409 connector_auth_revoked`. Access token живёт только на время запроса и нигде не сохраняется.
- `POST …/sync` с телом `{"mode": "incremental" | "reconciliation"}` (по умолчанию `incremental`; тело можно не
  передавать) → `202` с sync job: `{"id", "type": "sync", "data_source_id", "trigger", "mode", "status", "stats",
  "attempt", "max_attempts", "error": {"code"} | null, "queued_at", "started_at", "finished_at"}`. Без сохранённого
  курсора `mode` становится `initial` (полный обход). Требует `data_sources.sync` и `manage` к KB источника.
  Ошибки: `409 sync_in_progress` (уже есть `queued`/`running` job), `409 source_not_connected`,
  `409 connector_auth_revoked`, `409 source_not_active` (нет папки, `paused`, `disconnected`), для `upload` —
  `409 upload_source_managed_by_kb`, `mode = initial` → `422`; лимит `sync` — 6 запросов в час на источник
  (`429 rate_limited` + `Retry-After`). Audit `sync.requested` с `sync_job_id` и `mode`.
- Начальная синхронизация ставится сама, когда источник становится `active` (выбрана папка при валидных
  credentials или подключение источника с выбранной папкой); смена папки отменяет активный job
  (`source_reconfigured`) и ставит полный обход новой; `disconnect` и `DELETE` отменяют активные jobs. Дальше
  scheduler ставит инкрементальную синхронизацию по `sync.next_sync_at` и раз в сутки — reconciliation.
- `credentials` — `null`, пока источник не подключён; токены и ссылка на секрет не возвращаются никогда.
- `DELETE` → `200 {"documents_deleted": n}`: документы источника удаляются с purge, credentials удаляются,
  активные sync jobs отменяются, refresh token отзывается у провайдера после commit (best effort).
- `oauth/start` → `200 {"authorization_url": "…", "completion": "redirect" | "code", "state": "…" | null}`;
  `state` и `code_verifier` хранятся только в Redis (TTL 600 с, одноразово), без Redis — `503`. Повторное
  подключение заменяет секрет и отзывает прежний token. `completion = redirect` (Google, Microsoft): провайдер
  возвращает браузер на callback, `state` в ответе — `null`. `completion = code` (Яндекс,
  [ADR-040 §1a](adr/0040-yandex-disk-connector.md)): провайдер показывает код подтверждения на своей странице, UI
  открывает `authorization_url` в новой вкладке и отправляет код вместе с `state` в `oauth/code`.
- `oauth/code` — `{"state": "1–128 символов", "code": "1–2048 символов"}` → `200` с карточкой источника
  (`credentials` заполнены). Принимается только при старте с `completion = code` **этого** источника в **этой** сессии
  того же пользователя, в течение 10 минут после старта; `code_verifier` и `device_id` не покидают сервер. Ошибки:
  `422 oauth_code_invalid` с `attempts_left` (строка) — Яндекс отклонил код (опечатка, истёк, уже использован) или
  код пустой; за один старт — 5 попыток, при `attempts_left = "0"` нужно начать заново; `409 oauth_not_pending` —
  старта нет, он истёк, использован, начат в другой сессии или для другого источника (чужой `state` при этом
  сгорает), либо это старт с `completion = redirect`; `409` с кодом причины callback (`oauth_scope_missing`,
  `oauth_no_refresh_token`, `oauth_exchange_failed`, `oauth_not_configured`); `403 permission_denied` — нет права
  или доступа к KB; `503 oauth_unavailable` — нет Redis. Callback старт с `completion = code` не завершает
  (`oauth_state_invalid`).
- `disconnect` → `200` с карточкой: удаление credentials, отмена активных sync jobs, статус `disconnected`, revoke у
  провайдера после commit (best effort).
- Callback отвечает `303` с `Cache-Control: no-store` и `Referrer-Policy: no-referrer`; при неудаче
  `oauth=failed&reason=<code>`, где `code` — `oauth_state_invalid`, `oauth_unavailable`, `oauth_session_mismatch`,
  `oauth_forbidden`, `oauth_denied`, `oauth_provider_error`, `oauth_code_missing`, `oauth_not_configured`,
  `oauth_exchange_failed`, `oauth_no_refresh_token`, `oauth_scope_missing`. Без действительного `state` redirect идёт
  на `/knowledge-bases`; адрес строится сервером, параметры запроса в него не копируются.

Уточнения [ADR-021](adr/0021-microsoft-365-connector.md) для `type = microsoft_365` (с шага 10.1): без
клиента (`MICROSOFT_OAUTH_*` или §2.20) — `409 connector_not_configured`; `browse` без `parent_id` возвращает OneDrive учётной записи
(`kind = drive`) и сайты (`kind = site`, первые 100), `parent_id` сайта — его библиотеки (`drive`), библиотеки или
папки — вложенные папки (`folder`); ID записей непрозрачны (`site:…`, `drive:…`, `item:…`). `PATCH {"folder_id"}`
принимает ID записи `drive` или `folder` (сайт — `422 not_a_folder`, ID длиннее 512 — `string_too_long`);
`folder` в карточке — `{id, name}` выбранной папки: для библиотеки это её корень `item:{drive}:{root}` с именем
библиотеки, `config` хранит ещё `drive_id`. `disconnect` и `DELETE`
не отзывают токен у Microsoft (такого endpoint нет): секрет удаляется локально.

Уточнения [ADR-040](adr/0040-yandex-disk-connector.md) для `type = yandex_disk`: клиент задаётся только на
странице настроек (§2.20), без него — `409 connector_not_configured`; без `sync_interval_minutes` интервал —
60 минут. `browse` без `parent_id` возвращает одну запись корня Диска (`kind = drive`, выбирается как папка), ниже —
вложенные папки (`folder`); ID непрозрачны (`path:…`, ≤ 512 символов). `granted_scopes` — `cloud_api:disk.read`
(обязателен, иначе `oauth_scope_missing`) и `cloud_api:disk.info`. `disconnect`, `DELETE` и повторное подключение
отзывают токены у Яндекса (каждое подключение — своё устройство `device_id`). Ленты изменений нет:
инкрементальная синхронизация сравнивает `revision` Диска и при изменении обходит папку заново (скачиваются только
изменённые файлы).

UI обязан показывать **фактические** `granted_scopes` и предупреждение, что выбор папки не ограничивает OAuth token
(§7). Реализовано на странице KB (карточка «External sources», шаг 9.5): список источников KB
(`?knowledge_base_id=`), подключение через `authorization_url`, разбор `?source=&oauth=&reason=` после callback
(параметры убираются из адреса), folder picker на `browse`, sync, проверка подключения, расписание, disconnect,
удаление; состояние последнего sync — `GET /jobs?type=sync&data_source_id=&limit=1` (при `jobs.read`).

### 2.10 `knowledge-bases` (§5) — реализованы list, create, get, patch, delete, access, reindex, search

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/knowledge-bases` | KB, доступные пользователю; `sort`: `name` (по умолчанию), `-name`, `created_at`, `-created_at` | KB `read` | auth | — | — | — |
| POST | `/api/v1/knowledge-bases` | Создать (без `embedding_profile_id` — профиль по умолчанию, §2.22) | `knowledge_bases.manage` | auth | — | `kb.created` | — |
| GET | `/api/v1/knowledge-bases/{id}` | Карточка + статусы индексации | KB `read` | auth | — | — | — |
| PATCH | `/api/v1/knowledge-bases/{id}` | Изменить имя и описание (смена embedding profile пока не поддерживается) | KB `manage` | auth | — | `kb.updated` | — |
| DELETE | `/api/v1/knowledge-bases/{id}` | Удалить | `knowledge_bases.manage` | auth | — | `kb.deleted` | — |
| GET | `/api/v1/knowledge-bases/{id}/access` | Список доступа | KB `manage` | auth | — | — | — |
| PUT | `/api/v1/knowledge-bases/{id}/access` | Заменить список `{principal_type, principal_id, access_level}` | KB `manage` | auth | — | `kb.access.granted`, `kb.access.revoked` | — |
| GET | `/api/v1/knowledge-bases/{id}/sources` | **Вне 1.0.** Привязанные источники | KB `read` | auth | — | — | — |
| PUT | `/api/v1/knowledge-bases/{id}/sources/{data_source_id}` | **Вне 1.0.** Привязать источник | KB `manage` + `data_sources.read` | auth | — | `kb.source.attached` | — |
| DELETE | `/api/v1/knowledge-bases/{id}/sources/{data_source_id}` | **Вне 1.0.** Отвязать (документы источника исключаются из KB) | KB `manage` | auth | — | `kb.source.detached` | — |
| POST | `/api/v1/knowledge-bases/{id}/reindex` | Переиндексация KB | KB `manage` | auth | — | `kb.reindex.requested` | expensive |
| POST | `/api/v1/knowledge-bases/{id}/search` | Hybrid-поиск фрагментов без генерации ответа | KB `read` | auth | — | — | search |

Строки `sources` — **Вне 1.0**: внешний источник создаётся сразу для своей KB (`POST /data-sources` с
`knowledge_base_id`, §2.9), его источники KB перечисляет `GET /data-sources?knowledge_base_id=`.

**KB DTO (`200`/`201`):**

```json
{
  "id": "…", "name": "HR", "description": "Policies", "embedding_profile_id": "…",
  "indexing": { "documents_total": 3, "indexed": 1, "processing": 1, "failed": 1 },
  "my_access_level": "manage",
  "created_at": "…", "updated_at": "…"
}
```

`my_access_level` (`read` \| `manage`) — итоговый доступ текущего пользователя; frontend использует его только для
отображения элементов управления. Пользователь с `knowledge_bases.manage` имеет `manage` во всех KB; остальные —
по выданному доступу (прямому или через группу). KB без доступа → `404`, `read` там, где
нужен `manage` → `403`. Создание: тело `{name, description?, embedding_profile_id?}`; вместе с KB создаётся её
источник `upload`. Ошибки поля
`body.embedding_profile_id` (`422 validation_error`, `errors[].code`): `unknown_embedding_profile`,
`embedding_profile_not_active`, `dimensions_not_indexable`, `provider_unavailable`, `local_model_not_installed`,
`required` (профиль не передан, а профиля по умолчанию нет); занятое имя —
`409 knowledge_base_name_taken`. Настройки chunking через API не задаются (всегда значения по
умолчанию — [ARCHITECTURE.md §8.4](ARCHITECTURE.md)).

**Изменение (`PATCH`)** — тело `{name?, description?, embedding_profile_id?}`: меняются только переданные поля,
`description: null` очищает описание; имя нормализуется как при создании, занятое — `409 knowledge_base_name_taken`.
Вместе с именем переименовывается источник `upload`. `embedding_profile_id`, отличный от текущего, —
`422` с `errors[].code = embedding_profile_change_not_supported`: профиль меняет миграция (§2.21), потому что всем
документам нужны новые векторы. Запрос без изменений не пишет audit.

**Удаление (`DELETE`, только `knowledge_bases.manage`)** — одна транзакция: KB, её список доступа и связи с
источниками, источник `upload` и все его документы (`deletion_reason = kb_deleted`) удаляются, незавершённые jobs
отменяются (`error_code = kb_deleted`); документы сразу исключаются из поиска, файлы, chunks и векторы удаляет purge
(при недоступном брокере — периодический sweep). Имя KB освобождается. `204`; повторно — `404`.

**Доступ (`GET`/`PUT …/access`, KB `manage`)** — `PUT` заменяет список целиком:

```json
{ "grants": [ { "principal_type": "user", "principal_id": "…", "access_level": "read" },
              { "principal_type": "group", "principal_id": "…", "access_level": "manage" } ] }
```

Ответ обоих методов — `{items: [{principal_type, principal_id, name, email, access_level, granted_by, granted_at}]}`
(`name` — display name пользователя или имя группы, `email` — только у пользователей; удалённые пользователи и группы
не показываются). Не более 500 записей. Ошибки `422 validation_error` (`errors[].field` —
`body.grants.N.principal_id`): `duplicate_principal`, `unknown_principal` (нет живого пользователя или группы);
`body.grants` — `would_lose_manage`: пользователь без `knowledge_bases.manage` не может убрать собственный `manage`
(проверяется по новому списку с учётом групп). Неизменённые записи сохраняют `granted_by`/`granted_at`; audit —
`kb.access.granted` на каждую новую запись или смену уровня, `kb.access.revoked` на каждую удалённую. Изменение
действует со следующего запроса пользователя.

**Переиндексация (`POST …/reindex`, KB `manage`, профиль `expensive`)** — `202
{jobs_created, job_ids, already_queued, without_version}`: для каждого документа KB без queued/running job
создаётся job `reindex` (как `POST /documents/{id}/reindex`); документы с активным job остаются как есть.

**Поиск (`POST /knowledge-bases/{id}/search`)** — retrieval без LLM ([ARCHITECTURE.md §9.4](ARCHITECTURE.md),
[ADR-017](adr/0017-vector-storage.md), [ADR-018](adr/0018-full-text-search-configuration.md)). Тело
`{query, mode?, top_k?}`: `query` после нормализации (NFC, управляющие символы → пробелы, пробелы схлопываются)
1–1000 символов; `mode` — `hybrid` (по умолчанию), `vector`, `keyword`; `top_k` 1–50 (по умолчанию 8). Доступ к KB
проверяется до rate limit и до обращения к провайдеру; фильтры доступа и версий — в SQL (DATABASE_SCHEMA §5.11).

```json
{
  "mode": "hybrid",
  "items": [{
    "chunk_id": "…", "document_id": "…", "document_version_id": "…", "filename": "leave.md", "chunk_index": 1,
    "content": "…", "token_count": 42, "page_start": null, "page_end": null, "section_path": ["Отпуск", "Перенос"],
    "sheet_name": null, "row_start": null, "row_end": null,
    "score": 0.032787, "vector_rank": 1, "keyword_rank": 2
  }],
  "total_tokens": 42,
  "keyword_query_empty": false
}
```

`score` — взвешенная RRF-оценка (сумма `weight/(60 + rank)` по веткам; вес vector 1,0, keyword 0,1), `vector_rank`/`keyword_rank` — место в ветке или `null`.
Keyword-ветка ищет по **любому** слову запроса (стемминг русского и английского, операторы и кавычки — обычные
символы, [ADR-018](adr/0018-full-text-search-configuration.md) §3).
Одинаковый текст (`content_hash`) возвращается один раз. `keyword_query_empty: true` — запрос состоит только из
стоп-слов, работала лишь векторная ветка. Ошибки: `404` (нет KB или доступа), `422 validation_error` (`body.query`:
`empty_query`, `query_too_long`; `body.top_k`, `body.mode`), `409 embedding_unavailable` (профиль выведен из
эксплуатации, провайдер отключён или нет ключа; `mode: keyword` при этом работает), `429 rate_limited`,
`502 provider_error`, `502 egress_denied`, `504 provider_timeout` (без вывода провайдера).

Права документов внешнего источника не наследуются (§8 Document ACL, вне MVP): все, у кого есть доступ к KB, видят
все синхронизированные документы. Отдельное подтверждение при подключении источника (`acl_acknowledged`) — **Вне 1.0**.

### 2.11 `documents` (§5, §6) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/documents` | Список; обязательный фильтр `knowledge_base_id`; фильтры `processing_status`, `data_source_id`, `q`; `sort`: `-created_at` (по умолчанию), `created_at`, `filename`, `-filename` | KB `read` | auth | — | — | — |
| POST | `/api/v1/documents` | Upload (`multipart/form-data`: `knowledge_base_id`, `file`) → quarantine + ingestion job | KB `manage` | auth | — | `document.uploaded` | upload |
| GET | `/api/v1/documents/{id}` | Карточка: версия, MIME, checksum, размер, source ID, timestamps, processing status | KB `read` | auth | — | — | — |
| GET | `/api/v1/documents/{id}/versions` | Версии | KB `read` | auth | — | — | — |
| DELETE | `/api/v1/documents/{id}` | Удаление: немедленное исключение из retrieval + purge job | KB `manage` | auth | — | `document.deleted` | — |
| POST | `/api/v1/documents/{id}/reindex` | Переиндексация | KB `manage` | auth | — | `document.reindex.requested` | expensive |
| GET | `/api/v1/documents/{id}/versions/{version_id}/chunks/{chunk_id}/view` | Защищённый in-app source viewer (§5) | KB `read` | auth | — | — (`document.viewed` не пишется) | — |
| GET | `/api/v1/documents/{id}/versions/{version_id}/file` | Исходный PDF для встроенного viewer браузера ([ADR-032](adr/0032-original-pdf-viewing.md)) | KB `read` | auth | — | `document.file_opened` | — |

**Upload `202`:**

```json
{
  "document": { "id": "…", "filename": "Policy.pdf", "processing_status": "pending" },
  "job": { "id": "…", "type": "ingestion", "kind": "ingest", "status": "queued" }
}
```

Upload и документы из коннекторов проходят один pipeline ([ADR-008](adr/0008-unified-document-ingestion.md)); HTTP-запрос
только принимает файл в quarantine и ставит job. Поле `knowledge_base_id` должно идти **перед** `file`: доступ и
rate limit проверяются до записи первого байта. Каждый upload создаёт **новый** документ (загрузка новой версии
существующего документа и `Idempotency-Key` — **Вне 1.0**). Повторный `reindex` уже обработанной
версии завершается без изменений (`result: skipped_already_processed`). Исключение — версия, chunks которой
построены из текста старой ревизии парсера ([ADR-036](adr/0036-pdf-text-quality-and-reparsing.md)): job начинается со
стадии `fetch`, оригинал разбирается заново, новые chunks атомарно сменяют старые; до этого и при ошибке документ
остаётся `indexed` и находится по старым chunks.

Ошибки: `413 payload_too_large`, `415 unsupported_media_type` (MVP: PDF, DOCX, XLSX, TXT, CSV, Markdown; в 0.1.0 —
PDF, DOCX), `422 validation_error` (`errors[].code = empty_file` и др.), `409 source_unavailable`, `429`. Тип
определяется по содержимому, `filename` используется только для отображения и никогда — как путь в storage.
Лимит объёма загрузок в час (§8 п.5) пока не реализован; действует лимит числа запросов.

**Document DTO (`200`):**

```json
{
  "id": "…", "filename": "Policy.pdf", "mime_type": "application/pdf",
  "data_source": { "id": "…", "type": "upload" }, "external_id": "upload:…",
  "current_version": { "id": "…", "version_number": 1, "checksum_sha256": "…", "size_bytes": 2048,
                       "mime_type": "application/pdf", "page_count": 2, "status": "ready", "error_code": null,
                       "created_at": "…", "processed_at": "…" },
  "latest_version": { "…": "та же структура" },
  "processing_status": "indexed", "source_modified_at": null,
  "created_at": "…", "updated_at": "…"
}
```

`current_version` — версия, участвующая в retrieval; `latest_version` — последняя версия (в том числе в обработке
или `failed`, с `error_code` для отображения причины). `processing_status`: `pending` \| `processing` \|
`indexed` \| `failed` \| `skipped`. Документ без доступа или удалённый → `404`.

**Delete `204`:** документ сразу исключается из retrieval и списков, его активные jobs отменяются; purge chunks,
vectors и файлов выполняется сразу задачей `maintenance` (отсрочки нет — [DATABASE_SCHEMA.md §8](DATABASE_SCHEMA.md)).

**Reindex `202`:** `{ "job": <Job DTO §2.15>, "created": true }`; если у документа уже есть `queued`/`running` job,
возвращается он с `created: false`. Нет версии для обработки → `409 no_version`.

**Source viewer `200`:**

```json
{
  "document": { "id": "…", "filename": "Policy.pdf", "mime_type": "application/pdf" },
  "version": { "id": "…", "version_number": 3, "is_current": true, "original_viewable": true },
  "chunk": {
    "id": "…", "content": "…", "page_start": 12, "page_end": 12,
    "section_path": ["4. Отпуск", "4.2 Перенос"], "sheet_name": null, "row_start": null, "row_end": null
  },
  "context": { "before": ["…"], "after": ["…"] }
}
```

Доступ проверяется при **каждом** запросе (наличие цитаты в истории не даёт права). Удалённый/purged документ или
отозванный доступ → `404`. Текст отдаётся как данные; клиент отображает его без интерпретации HTML.
Реализация — `application/documents/viewer.py` (`ViewSource`): chunk отдаётся, только если принадлежит именно
этой версии этого документа; `context` — до 2 соседних chunks того же набора с каждой стороны (по `chunk_index`).
Любое несовпадение (чужой chunk, версия другого документа, неизвестные ID) неотличимо от отсутствия доступа:
`404 not_found` с одним и тем же `detail`. `is_current` — участвует ли версия в retrieval сейчас; старая версия,
chunks которой ещё не удалены, открывается с `is_current: false`. `Cache-Control: no-store`.
`original_viewable` (с 1.2) — можно ли открыть исходный файл этой версии (PDF, оригинал хранится).

**Исходный PDF `200`** ([ADR-032](adr/0032-original-pdf-viewing.md)): тело — байты оригинала потоком из storage,
`Range` не поддерживается. Правило доступа — как у source viewer (KB `read` на каждом запросе; удалённый документ,
чужая версия, версия не `ready`/`outdated`, оригинал, которого нет в storage → `404 not_found`). Не PDF →
`409 original_not_viewable`. Заголовки:

```
Content-Type: application/pdf
Content-Disposition: inline; filename="<ASCII>"; filename*=UTF-8''<имя, RFC 5987>
Content-Security-Policy: sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'
X-Content-Type-Options: nosniff
Cache-Control: private, no-store
Cross-Origin-Resource-Policy: same-origin
```

`sandbox` без `allow-same-origin` даёт файлу уникальный origin: скрипты PDF не видят cookie и API. Клиент открывает
`…/file#page=N` (N — `chunk.page_start`) в новой вкладке с `rel="noopener noreferrer"`. Каждое открытие пишет
`document.file_opened` (`target` — документ, `details` — `version_id`, `version_number`; без имени файла).

### 2.12 `assistants` (§5) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/assistants` | Без `assistants.manage` — только доступные для чата ([ADR-005](adr/0005-assistant-access-model.md)); с `assistants.manage` — все, с полем `availability` | `chat.use` / `assistants.manage` | auth | — | — | — |
| POST | `/api/v1/assistants` | Создать: instructions, LLM, embedding/retrieval profile, KB, context limits | `assistants.manage` | auth | — | `assistant.created` | — |
| GET | `/api/v1/assistants/{id}` | Карточка (instructions видны только с `assistants.manage`) | доступ к ассистенту | auth | — | — | — |
| PATCH | `/api/v1/assistants/{id}` | Изменить | `assistants.manage` | auth | — | `assistant.updated` | — |
| DELETE | `/api/v1/assistants/{id}` | Удалить | `assistants.manage` | auth | — | `assistant.deleted` | — |

**Доступ ([ADR-005](adr/0005-assistant-access-model.md)).** Ассистент доступен пользователю, только если у него есть
доступ ко всем KB ассистента; ассистент без KB — только пользователям с `assistants.manage`. Недоступный ассистент:
`GET /assistants/{id}` → `404`. Проверка повторяется на каждом запросе.

DTO — §4 `Assistant`. `GET /assistants` — cursor-пагинация, `sort`: `name` (по умолчанию), `-name`,
`created_at`, `-created_at`. Без `assistants.manage` и без `chat.use` — `403`. С `chat.use` список и карточка
содержат только доступные ассистенты (`instructions: null`); остальные — `404`. С `assistants.manage` — все
ассистенты, `instructions` и `availability` для **текущего** пользователя:

```json
{ "availability": { "available": false, "reason": "missing_kb_access" } }   // disabled | missing_kb_access
```

Ассистент без KB для `assistants.manage` доступен (предпросмотр, ADR-005 п.4); обычным пользователям он не виден
(`no_knowledge_bases` во внешних ответах не встречается — такие пользователи получают `404`).

Тело `POST`/`PATCH` (в `PATCH` применяются только переданные поля, `description: null` очищает описание):

```json
{ "name": "HR Assistant", "description": "…", "instructions": "…",
  "model_config_id": "…", "embedding_profile_id": "…", "knowledge_base_ids": ["…"],
  "extra_model_config_ids": ["…"],
  "retrieval": { "top_k": 8, "vector_top_k": 40, "keyword_top_k": 40, "rrf_k": 60,
                 "vector_weight": 1.0, "keyword_weight": 0.1 },
  "limits": { "max_context_tokens": 8000, "max_history_messages": 10, "max_output_tokens": 8192 },
  "status": "active" }
```

В `POST` обязательны `name`, `model_config_id`, `embedding_profile_id`; остальное — значения по умолчанию из примера
(`instructions` — пустая строка, `knowledge_base_ids` — пусто). `max_output_tokens` по умолчанию — 8192 (запас на
рассуждения моделей GPT-5, o-серии, Qwen3), но не больше `max_output_tokens` модели. Ошибки (`422 validation_error`, `errors[].code`):
`body.name` — `invalid_name`; `body.instructions` — `invalid_instructions` (≤ 20 000 печатных символов);
`body.model_config_id` — `unknown_model`, `model_disabled` (модель или провайдер выключены; проверяется при
установке или смене модели); `body.extra_model_config_ids` (добавлено в 1.2, [ADR-038](adr/0038-chat-model-choice-and-limit-indicator.md)) —
дополнительные модели на выбор в чате, до 10: `unknown_model` (нет модели, это не модель чата или провайдер удалён),
`model_disabled` (добавляемая модель или её провайдер выключены), `duplicate_model` (повтор или основная модель),
`out_of_range`; `body.embedding_profile_id` — `unknown_embedding_profile`, `embedding_profile_not_active`;
`body.knowledge_base_ids` — `unknown_knowledge_base` (нет KB или у вызывающего нет к ней доступа `read`),
`duplicate_knowledge_base`, `embedding_profile_mismatch` (все KB обязаны использовать embedding profile ассистента —
утверждено 2026-11-25), не более 20 KB; `body.retrieval` — `out_of_range` (правила retrieval: top_k 1–50,
ветки top_k–200, `rrf_k` 1–1000, веса 0–10 и не оба 0); `body.limits.*` — `out_of_range` (context 256–128 000,
история 0–100, ответ 1–128 000), `exceeds_model_limit` (больше `max_output_tokens` модели). Занятое имя —
`409 assistant_name_taken`. Удаление — soft delete, KB не затрагиваются; удалённая KB отвязывается от ассистентов.
Модель или провайдер, используемые живым ассистентом, не удаляются: `409 model_in_use` / `409 provider_in_use`.
Audit: `assistant.created`, `assistant.updated` (имена изменённых полей), `assistant.deleted` — без текста
instructions.

**Модели чата** (добавлено в 1.2, [ADR-038](adr/0038-chat-model-choice-and-limit-indicator.md)). Ответ содержит
`extra_model_config_ids` (как задано) и `models` — модели, которые пользователь может выбрать в чате сейчас: основная
первой (`default: true`), затем дополнительные по имени; выключенные модели и модели выключенных или удалённых
провайдеров не попадают. Удаление модели убирает её из `extra_model_config_ids` и не блокируется.

```json
{ "models": [ { "id": "…", "name": "GPT-5", "model_id": "gpt-5", "default": true },
              { "id": "…", "name": "gpt-5-mini", "model_id": "gpt-5-mini", "default": false } ] }
```

### 2.13 `conversations` (§5) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/conversations` | Мои диалоги (`assistant_id`; `sort=-last_message_at` (по умолчанию) \| `-created_at`) | `chat.use` | auth | — | — | — |
| POST | `/api/v1/conversations` | Создать диалог с ассистентом (`{ "assistant_id", "title"? }`) | `chat.use` + доступ к ассистенту | auth | — | — | — |
| GET | `/api/v1/conversations/{id}` | Диалог (только владелец) | владелец | auth | — | — | — |
| PATCH | `/api/v1/conversations/{id}` | Переименовать (`{ "title" }`, 1–200 символов) | владелец | auth | — | — | — |
| DELETE | `/api/v1/conversations/{id}` | Удалить (soft delete → purge задачей очистки) | владелец | auth | — | `conversation.deleted` | — |
| GET | `/api/v1/conversations/{id}/messages` | Сообщения с цитатами (`sort=-sequence` (по умолчанию) \| `sequence`) | владелец | auth | — | — | — |

Чужой или удалённый диалог → `404 not_found` для всех методов, в том числе для администратора. Новый диалог с
ассистентом, которым нельзя пользоваться сейчас (ADR-005; `disabled` — и для `assistants.manage`), → `404`. Название
по умолчанию — `New conversation`; первое сообщение в новом диалоге задаёт название из начала вопроса (§3), а после
первого завершённого ответа модель ассистента предлагает короткое название на языке вопроса (событие
`conversation_title`, §3.3; [ADR-037](adr/0037-generated-conversation-titles.md)). `title_source` (добавлено в 1.2):
`auto` — по вопросу или по умолчанию, `generated` — от модели, `user` — задано владельцем (`PATCH` или `title` при
создании); такое название модель не перезаписывает. Если название не удалось получить (ошибка провайдера, таймаут,
исчерпанный жёсткий лимит расходов, пустой ответ), остаётся название по вопросу. История
своего диалога читается и после потери доступа к ассистенту; `assistant.available` показывает, можно ли продолжить.
Ответы группы — `Cache-Control: no-store`; `POST`/`PATCH`/`DELETE` требуют `X-CSRF-Token` и доверенный `Origin`
(`403 csrf_failed`), как и `POST /chat/stream` и stop.

```jsonc
// Conversation
{ "id": "…", "title": "Перенос отпуска", "title_source": "generated",   // auto | generated | user
  "assistant": { "id": "…", "name": "HR", "available": true },   // имя сохраняется и у удалённого ассистента
  "model_config_id": null,          // выбранная в диалоге модель (ADR-038, добавлено в 1.2); null — основная
  "generating": false,              // сейчас пишется ответ (ADR-039, добавлено в 1.2)
  "created_at": "…", "updated_at": "…", "last_message_at": "…" }

// Message
{ "id": "…", "sequence": 2, "role": "assistant", "content": "… [c1]",
  "status": "completed",            // completed | streaming | stopped | failed
  "error_code": null,
  "finish_reason": "stop",          // stop | length | user_cancelled | null — как в message_complete (§3.3)
  "citations": [ /* как событие citation, §3.3 */ ],
  "generation_run_id": "…",         // у ответа ассистента (ADR-039, добавлено в 1.2); null у вопроса
  "created_at": "…", "completed_at": "…" }
```

`generating` (добавлено в 1.2, [ADR-039](adr/0039-background-answer-generation.md)) — у диалога есть генерация в
статусе `running`, начатая не раньше жёсткого таймаута плюс запас (зависшая после падения процесса не считается).
Ответ со `status = streaming` и его `generation_run_id` клиент дочитывает через `GET /chat/runs/{id}/stream` (§3.5).

### 2.14 `chat/stream` (§5, §6) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| POST | `/api/v1/chat/stream` | Отправить сообщение и получить SSE-поток ответа | `chat.use` + доступ к ассистенту и его KB | auth | `client_message_id` | — (метрики в `generation_runs`) | chat |
| POST | `/api/v1/chat/runs/{generation_run_id}/stop` | Остановить генерацию (§5) | владелец диалога | auth | — | — | — |
| GET | `/api/v1/chat/runs/{generation_run_id}/stream` | Дочитать SSE-поток ответа с начала или после `Last-Event-ID` (§3.5, добавлено в 1.2) | `chat.use`, владелец диалога | auth | — | — | — |

Подробно — в разделе 3. Реализация — `application/chat/send.py` (`SendMessage`, `Generation`),
`application/chat/background.py` (`BackgroundGenerations`, `FollowGeneration`), `application/chat/runs.py`
(`StopGeneration`, `SweepChat`), `api/v1/chat/`.

Авторизация чата ([ADR-005](adr/0005-assistant-access-model.md)): тело запроса **не содержит** идентификаторов KB или
источников — их вычисляет backend. Недоступный ассистент: новый диалог → `404 not_found`; сообщение в собственный
диалог → `403 assistant_unavailable`.
Генерация — в процессе API ([ADR-019](adr/0019-answer-generation-in-api-process.md)): лимит `chat` и не более 2
одновременных генераций на пользователя (`429 rate_limited` до начала потока); повтор `client_message_id` в диалоге
→ `409 message_already_sent` с `user_message_id` и `assistant_message_id`, без новой генерации (повтор ищется по
всем живым диалогам пользователя, так что повтор первого сообщения с `conversation_id = null` не создаёт второй
диалог).

Ошибки до начала потока (обычный problem+json): `401`; `403 permission_denied` (нет `chat.use`), `403
assistant_unavailable`; `404 not_found` (чужой или несуществующий диалог, недоступный ассистент нового диалога);
`409 message_already_sent`, `409 generation_in_progress` (в диалоге ещё пишется предыдущий ответ; в теле —
`generation_run_id`, ADR-039), `409 model_unavailable`, `409 embedding_unavailable` (профиль KB выведен из
эксплуатации или его провайдер недоступен); `422 validation_error` (`body.content` — 1–4000 печатных символов после
обрезки пробелов, переводы строк и табуляция допустимы; `body.assistant_id` обязателен без `conversation_id`;
лишние поля, в том числе идентификаторы KB, отклоняются); `429 rate_limited` + `Retry-After` (лимит `chat` или обе
одновременные генерации заняты, или занят общий лимит инсталляции `CHAT_MAX_CONCURRENT_GENERATIONS`);
`503 service_unavailable` (Redis).

Первое сообщение нового диалога (и первое сообщение диалога, созданного без заголовка) задаёт заголовок — начало
вопроса, до 80 символов.

`POST /chat/runs/{id}/stop` → `202` без тела; чужой или несуществующий run → `404`; Redis недоступен → `503`.

`GET /chat/runs/{id}/stream` → SSE (§3.5); чужой или несуществующий run → `404` (и для администратора); ответ готов и
его события истекли → `409 generation_finished`; Redis недоступен → `503`.

### 2.15 `jobs` (§11, §13 Фаза 11) — реализованы list, get и cancel для `ingestion` и `sync`, retry для `ingestion`

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/jobs` | Ingestion и sync jobs (`type`, `status`, `knowledge_base_id`, `data_source_id`); `sort`: `-queued_at` (по умолчанию), `queued_at` | `jobs.read` | auth | — | — | — |
| GET | `/api/v1/jobs/{type}/{id}` | Детали, stage, attempts, redacted error | `jobs.read` | auth | — | — | — |
| POST | `/api/v1/jobs/{type}/{id}/retry` | Повтор `failed`/`dead` или отменённого администратором ingestion job | `jobs.manage` | auth | — | `job.retried` | expensive |
| POST | `/api/v1/jobs/{type}/{id}/cancel` | Отмена `queued`/`running` | `jobs.manage` | auth | — | `job.cancelled` | — |

`{type}`: `ingestion` \| `sync` \| `usage` (пересчёт стоимости, §2.19). Список без `type` содержит ingestion jobs; `type=sync` — sync jobs (DTO как в ответе
`POST /data-sources/{id}/sync`, §2.9), фильтры `status`, `knowledge_base_id`, `data_source_id` и сортировка те же: у
каждого типа своя keyset-пагинация, смешанного списка нет. `GET /jobs/sync/{id}` — карточка sync job. Sync jobs не
повторяются через `/retry` (`409 job_not_retryable`, неизвестный ID — `404`): синхронизация запускается снова
расписанием или `POST /data-sources/{id}/sync`. Retry невозможен → `409 job_not_retryable`; `Idempotency-Key` для
retry не реализован (повтор того же запроса получает `409`, потому что job уже `queued`).

**Cancel** (шаг 11.4): `queued` или `running` job получает `status = cancelled` и `error.code = cancelled_by_admin`,
ответ `200` — DTO job; завершённый → `409 job_not_cancellable`. Worker останавливается на следующей защищённой
записи (pipeline и sync engine блокируют job и проверяют его статус перед каждой записью), сообщение из очереди
находит завершённый job и ничего не делает. Ingestion: версия, которую строил job, становится `failed` (кроме уже
`ready`, которую переиндексировали); документ остаётся `indexed`, если у него есть текущая версия, иначе `failed`;
неактивированный набор chunks retrieval не видит. Такой job можно повторить через `/retry`. Jobs, отменённые
удалением документа или источника (`document_deleted`, `source_deleted` и т. п.), не повторяются. Sync: документы,
уже переданные в ingestion, продолжают свои jobs; следующий sync продолжает с сохранённого cursor. Audit
`job.cancelled` (details: `document_id` или `data_source_id`, `previous_status`).

**Job DTO:**

```json
{
  "id": "…", "type": "ingestion", "kind": "ingest", "status": "failed", "stage": "embed",
  "result": null, "attempt": 3, "max_attempts": 3,
  "error": { "code": "provider_auth_failed", "message": "…" },
  "document_id": "…", "document_version_id": "…",
  "queued_at": "…", "started_at": "…", "finished_at": "…"
}
```

`kind`: `ingest` \| `reindex` \| `embed` (векторы другого профиля для готового документа, §2.21; отмена и повтор не
меняют статус документа); `error` хранится уже redacted (стабильный код и короткое сообщение без содержимого
документа и секретов).

### 2.16 `audit` (§8 п.9)

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/audit/events` | Журнал (`action`, `actor_user_id`, `actor`, `target_type`, `target_id`, `outcome`, `from`, `to`; `sort` = `-created_at` (по умолчанию) или `created_at`, `limit`, `cursor`) | `audit.read` | auth | — | — (`audit.viewed` — **Вне 1.0**) | general |
| GET | `/api/v1/audit/events/{id}` | Событие | `audit.read` | auth | — | — | general |

Реализовано (шаг 12.5). Аудит доступен только на чтение; endpoints изменения/удаления событий отсутствуют (`405`).
`from` — включительно, `to` — не включительно; время только с часовым поясом (иначе `422 validation_error`),
`from` не позже `to` (иначе `422 invalid_query_parameter`). Неизвестное событие — `404 not_found`. Ответ — `no-store`.

`AuditEvent`: `id`, `created_at`, `actor_type` (`user` | `anonymous` | `system` | `worker`), `actor_user_id`, `action`,
`target_type`, `target_id`, `outcome` (`success` | `denied` | `failure`), `correlation_id`, `ip_address`,
`user_agent`, `details` (объект; без секретов, токенов, паролей, email открытым текстом и содержимого документов —
SECURITY_MODEL.md §11).

Имена (добавлено после 1.1.0, без ломающих изменений): `actor` — `{id, display_name, email}` действующего пользователя
или `null` (событие без пользователя или учётная запись удалена); `target_label` — текущее имя объекта или `null`.
Имена берутся при чтении журнала, в самом событии хранятся только идентификаторы. Именуются пользователи, сессии
(именем владельца), группы, AI-провайдеры, модели и профили эмбеддингов — для любого читателя с `audit.read`; базы
знаний и ассистенты — только при `knowledge_bases.manage` и `assistants.manage` соответственно; документы, внешние
источники, диалоги и задачи — никогда (их имена могут раскрыть недоступное содержимое, ADR-005). Фильтр `actor`
(1–320 символов) — часть имени или email действующего пользователя без учёта регистра; `%` и `_` не шаблоны.

### 2.17 `system` ([ADR-006](adr/0006-initial-setup-and-system-configuration.md), [ADR-007](adr/0007-network-access-and-local-llm.md))

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/system/settings` | Instance Settings только на чтение (без секретов), включая network allowlist | `system.settings.read` | auth | — | — | general |
| GET | `/api/v1/system/updates` | Установленная версия и новый релиз ([ADR-041](adr/0041-upgrade-of-existing-installations.md) §7) | `system.settings.read` | auth | — | — | general |

Endpoints для **изменения** Instance Settings и allowlist **не существуют**: они меняются конфигурацией сервера и
перезапуском. Секретные значения представлены как `{ "configured": true }`.

**Реализовано сейчас** — только существующие настройки (остальные разделы появятся вместе с функциями):

```json
{
  "app_env": "production",
  "public_url": "https://kb.example.test",
  "setup_mode": "web",
  "session": { "idle_ttl_seconds": 86400, "absolute_ttl_seconds": 604800, "cookie_secure": true },
  "api_docs_enabled": false,
  "secrets": { "configured": true, "primary_key_id": "2026-11", "keys": 2 },
  "network": {
    "allowlist": [
      { "name": "local-ollama", "url": "http://ollama:11434", "purposes": ["llm", "embedding"],
        "provider_types": ["ollama"], "allowed_cidrs": ["172.30.10.0/24"] }
    ]
  },
  "connectors": {
    "google_drive": { "configured": true,
                      "redirect_uri": "https://kb.example.test/api/v1/data-sources/oauth/callback" },
    "microsoft_365": { "configured": false,
                       "redirect_uri": "https://kb.example.test/api/v1/data-sources/oauth/callback" },
    "yandex_disk": { "configured": false,
                     "redirect_uri": "https://oauth.yandex.ru/verification_code" }
  }
}
```

`secrets` — состояние key ring ([ADR-016](adr/0016-secret-encryption.md)) без значений ключей; `network.allowlist` —
записи `[[network.allowlist]]` из `CONFIG_FILE` ([ADR-007](adr/0007-network-access-and-local-llm.md)), пустой
список по умолчанию. `connectors.google_drive` — задан ли OAuth client (`GOOGLE_OAUTH_CLIENT_ID` и секрет или страница настроек, §2.20) и
redirect URI для регистрации в Google Cloud ([ADR-020](adr/0020-google-drive-connector.md)); секрет не возвращается.
`connectors.microsoft_365` — то же для приложения Entra ID (`MICROSOFT_OAUTH_TENANT_ID`, `MICROSOFT_OAUTH_CLIENT_ID`
и секрет, [ADR-021](adr/0021-microsoft-365-connector.md)); redirect URI общий, ни секрет, ни tenant не возвращаются.
`connectors.yandex_disk` — то же для приложения Yandex OAuth (только страница настроек §2.20,
[ADR-040](adr/0040-yandex-disk-connector.md)); `redirect_uri` — страница кода Яндекса
`https://oauth.yandex.ru/verification_code`: у приложений «Для доступа к API или отладки» его задаёт Яндекс
(ADR-040 §1a), без `PUBLIC_URL` — `null`, как у остальных.

Раздел `auth` ([ADR-026](adr/0026-oidc-single-sign-on.md)) — настройки входа, без client secret:
`{ "password_login_enabled": true, "oidc": { "enabled": true, "issuer": "https://id.example.test/realms/acme",
"display_name": "Acme SSO", "provisioning": "link_only", "allowed_email_domains": ["example.test"],
"redirect_uri": "https://kb.example.test/api/v1/auth/oidc/callback", "client_secret": { "configured": true } } }`.

Раздел `smtp` ([ADR-027](adr/0027-password-reset-by-email.md)) — relay из конфигурации сервера (`SMTP_*`), без
пароля и имени пользователя; настройки из БД (ADR-028) показывает `GET /mail/settings` (§2.18): `{ "configured": true, "host": "smtp.example.test", "port": 587, "security": "starttls",
"sender": "PlummyKnowledge <kb@example.test>", "auth": { "configured": true } }`; без `SMTP_HOST` — `configured:
false` и `null` в остальных полях (`configured` требует ещё `SMTP_FROM` и `PUBLIC_URL`).

`GET /system/updates` (добавлено после 1.1.0, без ломающих изменений; [ADR-041](adr/0041-upgrade-of-existing-installations.md) §7) —
установленная версия и результат последней проверки релизов. Сам запрос никуда не обращается: проверку делает
задача worker `plummy.maintenance.check_updates` раз в 6 часов и только при `UPDATE_CHECK_ENABLED=true` (по
умолчанию выключено — тогда `check_enabled: false`, `latest: null`, `update_available: false`). Учитываются только
стабильные релизы (без draft, prerelease и `-dev`).

```json
{
  "current_version": "1.1.0",
  "check_enabled": true,
  "checked_at": "2026-12-07T10:00:00Z",
  "latest": { "version": "1.2.0", "published_at": "2026-12-06T10:00:00Z",
              "release_url": "https://github.com/Dodoseek/PlummyKnowledge/releases/tag/v1.2.0" },
  "update_available": true,
  "major_upgrade": false,
  "last_error": null
}
```

`major_upgrade` — новый релиз меняет major (ломающие изменения, ADR-025). `last_error` — причина неудачной последней
проверки (`egress_denied`, `unavailable`, `rate_limited`, `invalid_response`); `latest` при этом остаётся от
предыдущей удачной проверки. Аудит обновления — событие `system.upgraded` (actor `system`, `details`:
`{"from", "to"}`), его пишет `migrate` командой `upgrade record-version`.

Дополнительные разделы (**Вне 1.0**; появятся как новые поля — minor, по мере появления лимитов
и storage):

```json
{
  "limits": { "upload_max_bytes": 52428800, "max_concurrent_generations_per_user": 2 },
  "storage": { "backend": "local" }
}
```

### 2.18 `mail` ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md) §2) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/mail/settings` | Действующие настройки почты (без пароля) | `system.mail.manage` | auth | — | — | general |
| PUT | `/api/v1/mail/settings` | Изменить настройки в БД, с паролем администратора | `system.mail.manage` | auth | — | `mail.settings_updated` | login |
| POST | `/api/v1/mail/test` | Синхронное тестовое письмо; успех ставит `verified_at` | `system.mail.manage` | auth | — | `mail.tested` | mail_test |

**`MailSettings`** (ответ всех трёх и поле `mail` состояния мастера):

```json
{
  "source": "server" | "database" | null,
  "configured": true,
  "public_url_configured": true,
  "host": "smtp.yandex.ru", "port": 465, "security": "starttls" | "tls",
  "sender": "PlummyKnowledge <kb@example.test>", "username": "kb@example.test",
  "password_configured": true, "provider": "yandex", "verified_at": "…" | null
}
```

`source: "server"` — задан `SMTP_HOST` (конфигурация сервера главнее, изменения → `409 mail_managed_by_server`);
`null` — почта не настроена. `configured` требует ещё `PUBLIC_URL`. Пароль relay не возвращается никогда.

**`MailSettingsInput`** (`PUT /mail/settings`, `PUT /setup/mail`): `{ "host", "port"?, "security", "sender",
"username"?, "password"?, "provider"? }`. `port` по умолчанию 587 (`starttls`) или 465 (`tls`); соединения без TLS
нет. `host` и `sender` — по правилам `SMTP_HOST`/`SMTP_FROM`; `provider` — ключ пресета интерфейса
(`[a-z0-9_-]{1,32}`), backend его не проверяет. Пустой или отсутствующий `password` оставляет сохранённый, но при смене
`host`, `port`, `security` или `username` пароль нужно ввести заново (`422 password_required`); без `username` пароль
удаляется. Сеть — по политике ADR-007 (внутренние адреса только через allowlist с назначением `mail`). Любое
изменение обнуляет `verified_at`.

- `PUT /mail/settings` дополнительно требует `"current_password"` (`422 invalid_current_password`, лимит `login` на
  email); администратор без пароля (только SSO) → `409 password_not_set` и меняет почту через `SMTP_*`.
- `POST /mail/test` — `{ "send_to": "…" }`; письмо на языке администратора (`users.locale`); ошибки как у
  `POST /setup/mail/test`, без настроек — `409 mail_not_configured`.

### 2.19 `usage` — расход AI и стоимость ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §8) — реализовано

Деньги и цены — **десятичные строки** (`"0.000675000000"`, цены за 1 млн токенов — `"0.250000"`), валюта `USD`;
float не используется. Токены — целые числа провайдера; `null` — провайдер не сообщил.

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/usage/prices` | Прайс-лист: действующие строки (`include_closed=true` — с историей) и `unpriced` — модели с событиями без цены за 90 дней | `usage.read` | auth | — | — | general |
| POST | `/api/v1/usage/prices` | Цена модели (`source=admin`); действующая строка того же ключа закрывается на `effective_from` | `providers.manage` | auth | — | `usage.price.created` | general |
| PATCH | `/api/v1/usage/prices/{id}` | Новая цена с `effective_from` (по умолчанию сейчас); старая строка закрывается, возвращается новая | `providers.manage` | auth | — | `usage.price.updated` | general |
| POST | `/api/v1/usage/prices/recalculate` | `{ "from", "to" }` (даты UTC, ≤ 400 дней) → `202` и job `usage` | `providers.manage` | auth | — | `usage.recalculate.requested` | general |
| GET | `/api/v1/usage/summary` | Итоги периода и предыдущего периода той же длины | `usage.read` | auth | — | — | general |
| GET | `/api/v1/usage/timeseries` | Ряды по бакетам (`interval`, `group_by`, `metrics`, `compare=previous`) | `usage.read` | auth | — | — | general |
| GET | `/api/v1/usage/breakdown` | Top N (`limit` 1–50, по умолчанию 10) + «остальные» по `group_by` | `usage.read` | auth | — | — | general |
| GET | `/api/v1/usage/events` | События (cursor, `sort`: `-occurred_at`, `occurred_at`), без текста запросов | `usage.read` | auth | — | — | general |
| GET | `/api/v1/usage/export.csv` | CSV событий периода, ≤ 100 000 строк | `usage.read` | auth | — | `usage.exported` | usage_export |
| GET | `/api/v1/usage/reconciliation` | Начислено и оценка по провайдерам с billing и дням | `usage.read` | auth | — | — | general |
| GET | `/api/v1/me/usage/summary` | Свои итоги (только события текущего пользователя) | сессия | auth | — | — | general |
| GET | `/api/v1/me/usage/timeseries` | Свои ряды (`group_by`: `assistant`, `model`) | сессия | auth | — | — | general |
| GET | `/api/v1/me/usage/breakdown` | Свои top N (`group_by`: `assistant` по умолчанию, `model`) | сессия | auth | — | — | general |
| GET | `/api/v1/me/usage/limits` | Лимиты, которые действуют на сообщение ассистенту выбранной моделью (`assistant_id`, `model_config_id`; [ADR-038](adr/0038-chat-model-choice-and-limit-indicator.md)) | `chat.use` + доступ к ассистенту | auth | — | — | general |
| GET | `/api/v1/usage/limits` | Лимиты расходов с расходом текущего месяца (`spent`, `used_percent`) | `usage.read` | auth | — | — | general |
| POST | `/api/v1/usage/limits` | Лимит на инсталляцию, провайдера, ассистента или пользователя → `201` | `providers.manage` | auth | — | `usage.limit.created` | general |
| PATCH | `/api/v1/usage/limits/{id}` | `amount`, `hard`, `thresholds`, `notify_email` | `providers.manage` | auth | — | `usage.limit.updated` | general |
| DELETE | `/api/v1/usage/limits/{id}` | Удалить лимит → `204` | `providers.manage` | auth | — | `usage.limit.deleted` | general |
| GET | `/api/v1/me/notifications` | Свои уведомления (cursor, `sort=-created_at`, `unread=true`) | сессия | auth | — | — | general |
| GET | `/api/v1/me/notifications/unread-count` | `{ "unread": n }` для колокольчика | сессия | auth | — | — | general |
| POST | `/api/v1/me/notifications/{id}/read` | Прочитано (идемпотентно; чужое → `404`) → `204` | сессия | auth | — | — | general |
| POST | `/api/v1/me/notifications/read-all` | Все свои прочитаны → `{ "marked": n }` | сессия | auth | — | — | general |

**`ModelPrice`:** `{ "id", "provider_type", "model_id", "match": "exact" | "prefix" | "any", "min_prompt_tokens",
"input_per_mtok", "cached_input_per_mtok", "cache_write_per_mtok", "output_per_mtok", "currency": "USD",
"effective_from", "effective_to", "source": "builtin" | "admin" }`. Ключ строки — `provider_type`, `model_id`,
`match`, `min_prompt_tokens` (ступень длинного промпта, как у Claude Haiku 5.5 свыше 100 000 токенов); у `any`
`model_id` пустой. Части цены `null` считаются по `input_per_mtok`. Тело `POST`: `{ "provider_type", "model_id",
"match"?, "min_prompt_tokens"?, "input_per_mtok", "cached_input_per_mtok"?, "cache_write_per_mtok"?,
"output_per_mtok"?, "effective_from"? }`; `PATCH` — только части цены и `effective_from`, не переданные части
становятся `null`. Цены — от 0 до 1 000 000, не больше 6 знаков после запятой (`422`). Начало раньше или равно
началу действующей строки → `409 price_conflict`; изменение закрытой строки → `409 price_closed`.

Стоимость события считается при записи — по цене, действовавшей в его время (exact → самый длинный prefix → any,
затем наибольшая ступень ≤ входных токенов, строка администратора раньше встроенной). Новая цена прошлые события не
меняет: для этого — пересчёт. Один пересчёт на инсталляцию: второй, пока первый `queued`/`running`, —
`409 usage_recalculation_running`.

**Job пересчёта** (`/jobs?type=usage`, `GET /jobs/usage/{id}`; retry → `409 job_not_retryable`, cancel →
`409 job_not_cancellable`):

```json
{ "id": "…", "type": "usage", "kind": "cost_recalculation", "status": "queued" | "running" | "succeeded" | "failed",
  "period_from": "2026-12-01", "period_to": "2026-12-05", "events_updated": 1520, "error_code": null,
  "queued_at": "…", "started_at": "…", "finished_at": "…" }
```

**Статистика.** Параметры: `from`, `to` — даты UTC (`to` включительно; по умолчанию последние 30 дней), период
≤ 400 дней. Фильтры — списки через запятую (каждый параметр один раз, ≤ 50 значений): `provider_id`,
`provider_type`, `model_id`, `assistant_id`, `user_id`, `knowledge_base_id`, `operation`, `status`; несуществующий
ID даёт пустой результат, неизвестное значение перечисления или параметр — `422 invalid_query_parameter`.
`interval` ∈ `auto` (≤ 2 дней — `hour`, ≤ 90 — `day`, иначе `week`), `hour` (≤ 7 дней), `day`, `week` (с понедельника),
`month`. `group_by` в `timeseries` — `provider`, `model`, `operation`, `status`, `error_code`; в `breakdown` — также
`assistant`, `user`, `knowledge_base` (по умолчанию `model`). `metrics` — набор из `cost_total`, `cost_billed`,
`cost_estimate`, `input_tokens`, `cached_input_tokens`, `cache_write_tokens`, `output_tokens`, `reasoning_tokens`,
`requests`, `errors`, `compute_ms`, `cached_savings`, `tokens_unknown` (по умолчанию все).

Данные: дни до сегодняшнего (UTC) — из дневных агрегатов, сегодня — из событий, поэтому вызов виден сразу.
`cost_estimate` — оценка по прайс-листу; `cost_billed` — сумма billing API за дни, которые провайдер считает
закрытыми (`day < data_complete_until`); `cost_total` — начисленное за закрытые дни плюс оценка за остальные;
`source` (`billed` | `estimate` | `mixed`) — у каждой точки и итога. Billing относится к провайдеру целиком, поэтому
при фильтре или группировке по пользователю, ассистенту, KB, модели, операции или статусу и при `interval=hour`
используется только оценка (`cost_billed = null`).

```json
// GET /usage/summary
{ "current": { "from": "2026-11-06", "to": "2026-12-05", "totals": {
    "requests": 1520, "errors": 3, "tokens_unknown": 1, "input_tokens": 912000, "cached_input_tokens": 40000,
    "cache_write_tokens": 0, "output_tokens": 210000, "reasoning_tokens": 0, "compute_ms": 0,
    "cost_estimate": "1.250000000000", "cost_billed": "0.900000000000", "cost_total": "1.150000000000",
    "cost_source": "mixed", "cached_savings": "0.009000000000" } },
  "previous": { "from": "2026-10-07", "to": "2026-11-05", "totals": { … } },
  "completeness": { "currency": "USD", "tokens_unknown_share": 0.000658, "unpriced_token_share": 0.0,
    "billing": [ { "provider_id": "…", "scope": "project:proj_abc", "status": "ok", "last_sync_at": "…",
                   "data_complete_until": "2026-12-05T00:00:00Z", "error_code": null } ] } }
// GET /usage/timeseries
{ "from": "…", "to": "…", "interval": "day", "group_by": "model",
  "series": [ { "group": "gpt-5-mini", "label": "gpt-5-mini",
                "points": [ { "bucket_start": "2026-12-05T00:00:00Z", "source": "estimate",
                              "values": { "requests": 12, "cost_estimate": "0.008100000000" } } ] } ],
  "previous": null, "completeness": { … } }
// GET /usage/breakdown — label: имя пользователя, ассистента, KB или провайдера; null, если удалён
{ "from": "…", "to": "…", "group_by": "user",
  "items": [ { "key": "…", "label": "Анна", "other": false, "totals": { … }, "month_cost": "0.4…",
               "sparkline": ["0.01…", …] },
             { "key": null, "label": null, "other": true, "totals": { … }, "month_cost": "0", "sparkline": [] } ],
  "completeness": { … } }
// GET /usage/reconciliation
{ "from": "…", "to": "…", "items": [ { "provider_id": "…", "day": "2026-12-04", "billed": "0.80…",
    "estimate": "1.00…", "difference": "-0.20…", "complete": true } ], "completeness": { … } }
```

`sparkline` — оценка по дням за последние ≤ 31 день периода; `month_cost` — оценка за текущий календарный месяц.
`export.csv` — столбцы событий (`id`, `occurred_at`, `operation`, `status`, `provider_id`, `provider_type`,
`model_id`, `user_id`, `assistant_id`, `conversation_id`, `knowledge_base_id`, `document_id`, токены, `compute_ms`,
`tokens_unknown`, `error_code`, `estimated_cost`, `price_id`); ячейки, начинающиеся с `= + - @`, табуляции или
`\r`, получают префикс `'`; больше 100 000 строк → `422`, сузьте период. `/me/usage/*` берёт пользователя только из
сессии: параметр `user_id` там неизвестен (`422`); `completeness.billing` пуст. `/me/usage/summary` дополнительно
отдаёт `limit` — свой лимит (`scope=user`) в формате `UsageLimit` или `null`.

`/me/usage/limits` (добавлено в 1.2, [ADR-038](adr/0038-chat-model-choice-and-limit-indicator.md) §3) — индикатор в
чате: лимиты инсталляции, провайдера выбранной модели, ассистента и самого пользователя (жёсткие и нет), в порядке
`instance`, `provider`, `assistant`, `user`; без лимитов — `{ "items": [] }`. `assistant_id` обязателен (ровно один);
без `model_config_id` — основная модель ассистента. Ассистент недоступен по ADR-005 → `404`; модель не входит в
разрешённые или непригодна → `422 invalid_query_parameter` с `query.model_config_id` / `model_not_allowed`. Суммы
(`amount`, `spent`, `currency`) — только у своего лимита или с `usage.read`, иначе `null`; идентификаторов и имён
провайдеров и ассистентов ответ не содержит.

```json
{ "items": [ { "scope": "provider", "period": "month", "hard": true, "used_percent": 50,
               "resets_at": "2027-01-01T00:00:00Z", "amount": null, "spent": null, "currency": null },
             { "scope": "user", "period": "month", "hard": false, "used_percent": 85,
               "resets_at": "2027-01-01T00:00:00Z", "amount": "20.000000000000",
               "spent": "17.000000000000", "currency": "USD" } ] }
```

**Лимиты и уведомления** ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §9). Месячный лимит (календарный месяц
UTC) сравнивается с **оценкой** стоимости в реальном времени (billing приходит с задержкой); модели без цены лимит не
расходуют.

```json
// UsageLimit
{ "id": "…", "scope": "instance" | "provider" | "assistant" | "user", "scope_id": null, "period": "month",
  "amount": "100.000000000000", "currency": "USD", "hard": true, "thresholds": [50, 80, 100],
  "notify_email": true, "spent": "42.500000000000", "used_percent": 42, "created_at": "…", "updated_at": "…" }
```

- Тело `POST`: `{ "scope", "scope_id"?, "amount", "hard"? (false), "thresholds"? ([50, 80, 100]), "notify_email"?
  (true) }`. `scope_id` обязателен для всех областей, кроме `instance` (там — пусто), и должен указывать на
  существующий объект (`422`); один лимит на область и объект — второй → `409 usage_limit_exists`. `amount` — больше
  0, не больше 10¹², не больше 6 знаков после запятой; `thresholds` — 1–10 различных целых процентов от 1 до 100.
  Изменение `amount` сбрасывает сработавшие в этом месяце пороги.
- **Нежёсткий** лимит только уведомляет. **Жёсткий** при расходе ≥ `amount` отклоняет новые вызовы провайдера:
  отправку сообщения в чат (до начала потока), поиск по KB по смыслу (режим `keyword` работает) и индексацию
  документа (job `failed` с `error_code = usage_limit_reached`, без повторов) — `429 usage_limit_reached` с
  `limit_scope`. Проверяются лимиты инсталляции, провайдера, ассистента и пользователя запроса. Ответ, начатый до
  исчерпания, не обрывается. Тесты соединения и профилей не блокируются.
- Пороги проверяются после каждого агрегирования (раз в 5 минут); порог срабатывает один раз в месяц, при
  нескольких сразу — уведомление о старшем. Получатели — пользователи с `providers.manage`, для лимита `user` — и сам
  пользователь; письмо — каждому, если `notify_email` и почта настроена.

```json
// Notification
{ "id": "…", "kind": "usage_limit_threshold" | "usage_limit_reached" | "billing_sync_failed",
  "params": { "limit_id": "…", "scope": "provider", "scope_id": "…", "threshold": 80, "used_percent": 85,
              "spent": "8.500000", "amount": "10", "currency": "USD", "month": "2026-12-01", "hard": true },
  "created_at": "…", "read_at": null }
```

`params` содержит только идентификаторы, проценты и суммы; у `billing_sync_failed` —
`{ "provider_id", "failures", "error_code" }` (после 3 неудачных синхронизаций подряд). Уведомления хранятся 90 дней.

---

### 2.20 `connectors` — OAuth-клиенты внешних источников ([ADR-034](adr/0034-connector-oauth-clients-in-database.md) §2) — реализовано

| Метод | Путь | Назначение | Permission | Scope | Idem | Audit | RL |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/connectors` | Состояние клиента каждого типа (без секрета) | `system.connectors.manage` | auth | — | — | general |
| PUT | `/api/v1/connectors/{type}` | Сохранить клиента в БД, с паролем администратора | `system.connectors.manage` | auth | — | `connectors.settings_updated` | login |
| POST | `/api/v1/connectors/{type}/delete` | Удалить клиента и его секрет, с паролем администратора | `system.connectors.manage` | auth | — | `connectors.settings_deleted` | login |

`{type}` — `google_drive` | `microsoft_365` | `yandex_disk` (иное — `422`). **`ConnectorSettings`** (элемент `items` списка и ответ
`PUT`/`delete`):

```json
{
  "type": "google_drive",
  "source": "server" | "database" | null,
  "configured": true,
  "client_id": "123-abc.apps.googleusercontent.com",
  "tenant_id": null,
  "client_secret_configured": true,
  "redirect_uri": "https://kb.example.com/api/v1/data-sources/oauth/callback" | null,
  "public_url_configured": true,
  "updated_at": "…" | null
}
```

`source: "server"` — клиент задан переменными `GOOGLE_OAUTH_*` / `MICROSOFT_OAUTH_*` (главнее, изменения →
`409 connector_managed_by_server`; у `yandex_disk` переменных нет, только `database`); `null` — не настроен. `configured` требует ещё `PUBLIC_URL`. Секрет клиента не
возвращается никогда. `redirect_uri` у `yandex_disk` — страница кода Яндекса `https://oauth.yandex.ru/verification_code`
(ADR-040 §1a), у остальных — callback приложения; без `PUBLIC_URL` — `null`.

- `PUT` — `{ "client_id", "tenant_id"?, "client_secret"?, "current_password" }`. `client_id` — 1–256 символов
  `[A-Za-z0-9._~:@+/=-]` (`422 invalid_client_id`); `tenant_id` обязателен для `microsoft_365` (`422 tenant_required`)
  и проверяется как `MICROSOFT_OAUTH_TENANT_ID` (`422 invalid_tenant`), для `google_drive` и `yandex_disk` запрещён
  (`422 tenant_not_allowed`). Пустой или отсутствующий `client_secret` оставляет сохранённый, но для нового клиента или
  tenant обязателен (`422 client_secret_required`). Без key ring — `503 secrets_not_configured`.
- `POST …/delete` — `{ "current_password" }`; без сохранённого клиента — `404`.
- Неверный `current_password` — `422 invalid_current_password` (лимит `login` на email, audit `denied`);
  администратор без пароля (только SSO) — `409 password_not_set`.
- Новый `client_id` или `tenant_id` и удаление отзывают подключения источников этого типа: учётные данные `revoked`,
  источник `error` с `connector_auth_revoked` (подключить заново). Замена только секрета подключения сохраняет.

### 2.21 `embedding-migrations` — смена embedding-профиля баз знаний ([ADR-042](adr/0042-switching-embedding-profile.md)) — реализовано

| Метод | Путь | Назначение | Право | CSRF | Idempotency | Audit | Rate limit |
|---|---|---|---|---|---|---|---|
| POST | `/api/v1/embedding-migrations` | Начать перевод → `202` | `knowledge_bases.manage` | да | — | `kb.embedding_migration.started` | expensive |
| GET | `/api/v1/embedding-migrations` | Список (cursor, `status`, `sort`: `-created_at` \| `created_at`) | `knowledge_bases.manage` | — | — | — | — |
| GET | `/api/v1/embedding-migrations/{id}` | Состояние и прогресс | `knowledge_bases.manage` | — | — | — | — |
| POST | `/api/v1/embedding-migrations/{id}/retry` | Новые jobs документам с ошибкой → `202` | `knowledge_bases.manage` | да | — | — | expensive |
| POST | `/api/v1/embedding-migrations/{id}/cancel` | Отменить; поиск остаётся на прежнем профиле | `knowledge_bases.manage` | да | — | `kb.embedding_migration.cancelled` | — |

Тело `POST`: `{target_profile_id, knowledge_base_ids}` (1–200). Ответ всех маршрутов:

```json
{
  "id": "…", "status": "running", "target_profile_id": "…",
  "knowledge_bases": [ { "id": "…", "name": "HR", "previous_profile_id": "…" } ],
  "progress": { "documents_total": 120, "documents_ready": 80, "documents_failed": 1,
                "failed_documents": [ { "document_id": "…", "filename": "a.pdf", "job_id": "…",
                                        "error_code": "provider_auth_failed" } ] },
  "error_code": null, "created_at": "…", "finished_at": null
}
```

- `status`: `running` → `completed` \| `failed` \| `cancelled`; `progress` есть только у `running`, в
  `failed_documents` — первые 20. `error_code`: `embedding_profile_unavailable`, `embedding_migration_incomplete_group`
  (у `failed`), `knowledge_bases_deleted` (у `cancelled`).
- До `completed` поиск и чат работают на прежнем профиле. Базы знаний и их ассистенты переключаются одной
  транзакцией, когда векторы нового профиля есть у каждого chunk текущих версий. Документ с ошибкой держит
  переключение, пока его не повторят или не удалят.
- `422` (`errors[].code`): `unknown_embedding_profile`, `embedding_profile_not_active`, `provider_unavailable`, `local_model_not_installed`,
  `provider_disabled`, `dimensions_not_indexable`, `chunks_exceed_model_input` (поле `target_profile_id`);
  `unknown_knowledge_base`, `already_uses_profile` (поле `knowledge_base_ids`).
- `409`: `embedding_migration_running`, `embedding_migration_incomplete_group`; `retry` и `cancel` завершённой
  миграции — `invalid_state`.
- Откат — новая миграция на прежний профиль: сохранённые векторы используются повторно.

### 2.22 `settings/embedding-providers` — модель для новых баз знаний и локальная BGE-M3 ([ADR-043](adr/0043-local-bge-m3-embeddings.md)) — реализовано

| Метод | Путь | Назначение | Право | CSRF | Idempotency | Audit | Rate limit |
|---|---|---|---|---|---|---|---|
| GET | `/api/v1/settings/embedding-providers` | Активные профили, профиль по умолчанию, состояние BGE-M3 | `providers.read` | — | — | — | — |
| PUT | `/api/v1/settings/embedding-providers/active` | Выбрать модель для новых KB | `providers.manage` | да | да | `embedding_provider.activated` | — |
| GET | `/api/v1/settings/embedding-providers/bge-m3/status` | Состояние файлов и памяти, прогресс | `providers.read` | — | — | — | — |
| POST | `/api/v1/settings/embedding-providers/bge-m3/download` | Скачать и установить в фоне → `202` | `providers.manage` | да | да | `local_model.download_requested` | — |
| POST | `/api/v1/settings/embedding-providers/bge-m3/download/cancel` | Отменить и убрать скачанное → `202` | `providers.manage` | да | да | `local_model.download_cancelled` | — |
| PATCH | `/api/v1/settings/embedding-providers/bge-m3/settings` | `{batch_size?, max_tokens?, auto_unload_timeout?}` | `providers.manage` | да | — | `local_model.settings_updated` | — |
| POST | `/api/v1/settings/embedding-providers/bge-m3/load` | Начать загрузку в память → `202` | `providers.manage` | да | да | `local_model.loaded` | — |
| POST | `/api/v1/settings/embedding-providers/bge-m3/unload` | Освободить память; файлы остаются | `providers.manage` | да | да | `local_model.unloaded` | — |
| POST | `/api/v1/settings/embedding-providers/bge-m3/test` | Тестовый вектор: `{status, latency_ms, dimensions, error}` | `providers.manage` | да | — | — | provider_test |
| DELETE | `/api/v1/settings/embedding-providers/bge-m3` | Удалить файлы модели в фоне → `202` | `providers.manage` | да | да | `local_model.deleted` | — |

`GET ""` и `PUT /active` отвечают `{items, default_embedding_profile_id, bge_m3}`; `bge_m3` — тот же объект, что и у
остальных маршрутов:

```json
{
  "name": "BGE-M3 (Local)", "repository": "BAAI/bge-m3", "revision": "5617a9f6…", "license": "MIT",
  "languages": "100+", "dimensions": 1024, "max_sequence_length": 8192,
  "installation_status": "installed", "stage": null, "downloaded_bytes": 2284696739,
  "download_size": 2284696739, "progress_percent": 100, "disk_usage": 2284697410, "error": null,
  "service_available": true, "runtime_status": "unloaded", "runtime_error": null, "is_loaded": false,
  "device": null, "memory_usage": null, "last_used_at": null, "active_requests": 0, "queued_requests": 0,
  "is_active": true, "is_default": true, "knowledge_bases": 2, "migrating": false, "embedding_profile_id": "…",
  "batch_size": 8, "max_tokens": 1024, "auto_unload_timeout": 600, "auto_unload_managed": false
}
```

- Два независимых состояния: файлы — `installation_status` (`not_downloaded`, `downloading`, `verifying`, `installed`,
  `deleting`, `error`), память — `runtime_status` (`unloaded`, `loading`, `ready`, `unloading`, `error`; `null`, если
  сервис модели не запущен). `memory_usage` — измеренное значение или `null`.
- `PUT /active` принимает **одно** из: `{"provider": "bge-m3"}` или `{"embedding_profile_id": "…"}`; `null` убирает
  профиль по умолчанию. Существующие KB не меняются — их переводит §2.21. В память модель не загружается.
- `is_active` — профиль по умолчанию или используется хотя бы одной KB.
- Адрес сервиса, репозиторий и revision через API не задаются. Провайдер типа `local_bge_m3` создаётся активацией:
  `POST /providers`, его `base_url`, `api_key` и новые профили — `422` (`managed_automatically`), chat-модели — `422`
  (`capability_not_supported`).
- Повторный `download` во время скачивания и для установленной модели ничего не запускает и отвечает `202` с текущим
  состоянием. Прогресс — polling `…/status`.
- `error`: `insufficient_disk_space`, `storage_unavailable`, `download_failed`, `checksum_mismatch`,
  `endpoint_not_allowed`, `invalid_vectors`, `runtime_unavailable` или код сервиса модели (`model_load_failed`,
  `out_of_memory`, `device_unavailable`, …).
- `409`: `local_model_not_installed`, `local_model_in_use` (с `knowledge_base_ids`), `local_model_busy`,
  `local_model_operation_running`, `setting_managed_by_server` (с `variable`). `503`: `embedding_service_unavailable`,
  `local_model_runtime_failed` (с `reason`). `422`: `out_of_range` у настроек.

## 3. Chat streaming — SSE (§5, §6)

### 3.1 Запрос

```http
POST /api/v1/chat/stream
Accept: text/event-stream
Content-Type: application/json
X-CSRF-Token: …

{
  "conversation_id": "…",        // null → создаётся новый диалог
  "assistant_id": "…",           // обязателен, если conversation_id = null
  "content": "Как перенести отпуск?",
  "client_message_id": "…",      // UUID, генерирует клиент; повтор не создаёт дубликат
  "model_config_id": "…"         // необязательно (ADR-038, добавлено в 1.2): одна из `models` ассистента
}
```

`model_config_id` выбирает модель ответа из `models` ассистента и сохраняется в диалоге; без него отвечает модель,
сохранённая в диалоге, а если её больше нет среди разрешённых — основная модель ассистента. Модель не из списка,
выключенная или удалённая → `422 validation_error` (`body.model_config_id`, `model_not_allowed`) до сохранения
вопроса и вызова провайдера. Провайдер определяется по модели на сервере; жёсткий лимит провайдера выбранной модели
отказывает `429 usage_limit_reached`.

Ошибки, обнаруженные **до** начала потока (аутентификация, CSRF, валидация, права, rate limit), возвращаются
обычным HTTP-ответом в формате §1.5. Поскольку метод — `POST`, клиент использует `fetch` со стримингом, а не
`EventSource`.

**Цитата из чата.** Веб-интерфейс передаёт выделенный в диалоге текст внутри `content`, отдельного поля нет:
строки цитаты с префиксом `> ` (пустая строка цитаты — `>`), затем пустая строка и сам вопрос, например
`"> Отпуск переносится заявлением.\n\nЗа сколько дней подавать?"`. Цитата входит в лимит длины `content`, в
поисковый запрос и в историю, которую видит модель; сообщение хранится как отправлено. Название нового диалога
берётся из текста после цитаты. Интерфейс показывает такую цитату отдельным блоком над вопросом; ведущие строки
`>` без пустой строки и текста после них считаются обычным текстом.

### 3.2 Ответ

```http
HTTP/1.1 200 OK
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache, no-store
X-Accel-Buffering: no
X-Request-ID: …
```

Формат кадра; `data` — одна строка JSON, `id:` (добавлено в 1.2, [ADR-039](adr/0039-background-answer-generation.md))
— позиция события в потоке генерации, для `Last-Event-ID` (§3.5). У `heartbeat` и у синтетического `error`
`interrupted` поля `id:` нет:

```text
id: 1733560000000-1
event: token
data: {"delta":"Перенос возможен "}

```

### 3.3 События (§5)

| Событие | Когда | `data` |
|---|---|---|
| `message_start` | Первым, после сохранения сообщения пользователя и пустого ответа со статусом `streaming` | `{ "conversation_id", "user_message_id", "assistant_message_id", "generation_run_id", "created_at" }` |
| `token` | Фрагмент ответа | `{ "delta": "…" }` |
| `citation` | Когда в ответе впервые встречается **валидный** citation ID | см. ниже |
| `message_complete` | Последним при успехе или остановке | `{ "assistant_message_id", "finish_reason": "stop" \| "length" \| "user_cancelled", "citation_ids": ["c1","c3"], "usage": { "prompt_tokens", "completion_tokens" } }` |
| `error` | Ошибка после начала потока; поток закрывается | `{ "code", "message", "retryable", "correlation_id" }` |
| `heartbeat` | Каждые 15 с при отсутствии других событий | `{ "ts": "…" }` |
| `conversation_title` | После `message_complete` первого завершённого ответа диалога, если модель дала название и владелец не переименовал диалог (добавлено в 1.2, [ADR-037](adr/0037-generated-conversation-titles.md)); поток закрывается после него | `{ "conversation_id", "title" }` |

Клиенты пропускают неизвестные события. После `message_complete` поток может оставаться открытым ещё до ~15 с,
пока генерируется название; ответ к этому моменту сохранён и слот генерации освобождён. Ошибка названия события
`error` не порождает.

Коды `error`: `provider_timeout` (жёсткий timeout ответа `CHAT_GENERATION_TIMEOUT_SECONDS` или timeout провайдера,
`retryable: true`), `provider_rate_limited`, `provider_unavailable` (`retryable: true`), `provider_auth_failed`,
`provider_bad_request`, `provider_model_not_found`, `provider_content_filtered`, `provider_invalid_response`,
`egress_denied`, `provider_error`, `embedding_unavailable` (ошибка поиска по KB), `usage_limit_reached` (жёсткий
лимит расходов исчерпан при поиске по KB, ADR-031 §9), `interrupted` (процесс API остановился или погиб во время
генерации, `retryable: true`; добавлено в 1.2, ADR-039), `output_limit_reached` (модель израсходовала весь лимит
ответа ассистента `max_output_tokens` — обычно на рассуждения — и не написала ни одного видимого символа;
токены учитываются в расходе), `internal_error`. `message` —
фиксированный текст без ответа провайдера. Частичный ответ сохраняется со статусом `failed` и `error_code` = коду
события. `usage` в `message_complete` — `null`, если провайдер не сообщил токены. Непустой ответ, обрезанный по лимиту, — не
ошибка: `message_complete` с `finish_reason: "length"`, сообщение `completed` с тем же `finish_reason` (§2.13).

`citation`:

```json
{
  "citation_id": "c1",
  "document_id": "…",
  "document_version_id": "…",
  "chunk_id": "…",
  "filename": "Policy.pdf",
  "page": 12,
  "section": "4.2 Перенос",
  "sheet": null,
  "row": null,
  "snippet": "…",
  "viewer_route": "/viewer/documents/{document_id}/versions/{version_id}?chunk={chunk_id}",
  "links": ["https://intranet.example.com/hr/leave"]
}
```

`links` (добавлено в 1.2, аудит SEC-05) — http(s)-адреса, записанные в процитированном фрагменте дословно (в порядке
появления, без повторов, не больше 20, каждый до 2048 символов). Клиент делает ссылку ответа кликабельной, только
если её адрес совпадает с одним из `links` цитат этого ответа; иначе показывает её текстом. У цитат, сохранённых до
ревизии `0028`, — `[]`. То же поле — у цитат в `GET /conversations/{id}/messages`.

### 3.4 Правила цитирования (§6, §12)

1. Перед вызовом модели backend присваивает каждому отобранному chunk временный citation ID (`c1`, `c2`, …),
   действующий только в рамках этой генерации.
2. Модель получает инструкцию ссылаться только на эти ID в формате `[c1]` (несколько — `[c1][c3]`). Правила — в system-части запроса, chunks — только в экранированном блоке `<documents>`.
3. Backend буферизует потенциальные маркеры в потоке: валидный ID пропускается в `token` и порождает `citation`
   (один раз на ID); **невалидный ID удаляется** из текста и учитывается в
   `generation_runs.rejected_citation_count`. Групповой маркер `[c1, c3]` разбирается по одному ID и
   переписывается как `[c1][c3]`; незавершённый маркер в конце потока остаётся обычным текстом. Реализация —
   `application/retrieval/context.py` (`CitationRegistry`, `CitationFilter`).
4. В `message_citations` сохраняются только валидированные цитаты.
5. Если подходящих chunks не найдено, модель получает инструкцию корректно отказать; ответ без цитат допустим только
   как отказ/уточнение (§6).

### 3.5 Остановка генерации (§5)

`POST /api/v1/chat/runs/{generation_run_id}/stop` → `202`. Поток завершается событием `message_complete` с
`finish_reason = "user_cancelled"` (не позднее ~0,5 с: флаг в Redis проверяется между фрагментами и пока поток
ждёт провайдера); частичный ответ и уже выданные цитаты сохраняются, сообщение — `stopped`. Повторный вызов для уже
завершённой генерации → `202` без эффекта (идемпотентно).

**Разрыв соединения не останавливает генерацию** (изменено в 1.2, [ADR-039](adr/0039-background-answer-generation.md);
до этого ответ сохранялся как `stopped` с `error_code = client_disconnected`). Ответ пишется фоновой задачей процесса
API до конца, до остановки или до жёсткого таймаута и сохраняется в диалоге; события хранятся в Redis ещё 10 минут
после окончания. Остановить генерацию можно только `stop`.

Дочитать поток — `GET /api/v1/chat/runs/{generation_run_id}/stream` (`Accept: text/event-stream`, только владелец
диалога). Без заголовка `Last-Event-ID` отдаются все события с `message_start`, с ним — следующие после указанного
`id` (формат `<число>-<число>`, иначе `422`). Поток идёт вживую до `message_complete` или `error` (и
`conversation_title`, если он будет). Если событий нет дольше 30 с и генерация уже не `running`, поток закрывается
без события — ответ сохранён, клиент читает сообщения; если событий нет дольше жёсткого таймаута плюс 60 с — событие
`error` `interrupted`. Ответ готов, а события истекли → `409 generation_finished`.

Пока в диалоге пишется ответ, новое сообщение в него получает `409 generation_in_progress` до сохранения вопроса.
При штатной остановке процесса API идущие ответы сохраняются со статусом `failed` и `error_code = interrupted`, в
поток уходит `error` `interrupted`, слот генерации освобождается. Аварийно прерванные ответы переводит в `failed`
`interrupted` задача очистки ADR-019.

---

## 4. Ключевые DTO (обзор; поля — по OpenAPI-схеме)

```jsonc
// KnowledgeBase
{
  "id": "…", "name": "HR", "description": "…",
  "embedding_profile_id": "…",
  "indexing": { "documents_total": 120, "indexed": 117, "processing": 2, "failed": 1 },
  "my_access_level": "manage",
  "created_at": "…", "updated_at": "…"
}

// Document
{
  "id": "…", "filename": "Policy.pdf", "mime_type": "application/pdf",
  "data_source": { "id": "…", "type": "upload" },
  "external_id": "…",
  "current_version": { "id": "…", "version_number": 3, "checksum_sha256": "…", "size_bytes": 482133, "status": "ready" },
  "processing_status": "indexed",
  "source_modified_at": "…", "created_at": "…", "updated_at": "…"
}

// Assistant
{
  "id": "…", "name": "HR Assistant", "description": "…",
  "instructions": "…",                           // только для assistants.manage
  "model_config_id": "…", "embedding_profile_id": "…",
  "knowledge_base_ids": ["…"],
  "retrieval": { "top_k": 8, "vector_top_k": 40, "keyword_top_k": 40, "rrf_k": 60,
                 "vector_weight": 1.0, "keyword_weight": 0.1 },
  "limits": { "max_context_tokens": 8000, "max_history_messages": 10, "max_output_tokens": 1024 },
  "status": "active",
  "availability": { "available": true, "reason": null },   // ADR-005
  "created_at": "…", "updated_at": "…"
}

// Job
{
  "id": "…", "type": "ingestion", "kind": "ingest", "status": "failed", "stage": "parse",
  "attempt": 3, "max_attempts": 3,
  "error": { "code": "parse_timeout", "message": "Parsing exceeded time limit." },
  "queued_at": "…", "started_at": "…", "finished_at": "…"
}
```

## 5. Rate limits (§5, §8 п.5)

Все профили реализованы ([ADR-013](adr/0013-auth-session-strategy.md), [ADR-015](adr/0015-user-activation-links.md),
[ADR-019](adr/0019-answer-generation-in-api-process.md), шаг 12.5). Значения — константы, кроме `general`
(`RATE_LIMIT_GENERAL_PER_MINUTE`); сами значения в контракт не входят и могут меняться в minor, коды `429
rate_limited` и `Retry-After` — входят.
Хранилище счётчиков — Redis; при его недоступности эти endpoints отвечают `503` — кроме `general`, который тогда
пропускает запросы с предупреждением в логе (он ограничивает только нагрузку; SECURITY_MODEL.md §13).

| Профиль | Лимит | Ключ |
|---|---|---|
| `login` | 5/мин и 20/час на IP + email; 30/мин на IP; 10 неудачных попыток за 15 мин на email; у `password/reset-request` ещё 3/час на email ([ADR-027](adr/0027-password-reset-by-email.md)) | IP, SHA-256(email) |
| `setup` | 5/мин (`setup/initialize`) | IP |
| `setup_wizard` | 60/мин на шаги мастера; 10 неверных токенов или кодов за 15 мин ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md)) | IP |
| `mail_test` | 20/час тестовых писем (мастер и `/mail/test`) | IP |
| `activation` | 10/мин (`auth/activate`, `auth/password/reset`) | IP |
| `oidc` | 30/мин на `oidc/start` и 30/мин на `oidc/callback` ([ADR-026](adr/0026-oidc-single-sign-on.md) §7), вместе с `general` | IP |
| `upload` | 30/мин (размер файла — `UPLOAD_MAX_BYTES`; лимит объёма в час — **Вне 1.0**) | пользователь |
| `chat` | 20/мин, не более 2 одновременных генераций (утверждён в [ADR-019](adr/0019-answer-generation-in-api-process.md)); не более `CHAT_MAX_CONCURRENT_GENERATIONS` (32) на инсталляцию | пользователь; инсталляция |
| `provider_test` | 10/мин | инсталляция |
| `billing_sync` | 1 / 5 мин | провайдер ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §6) |
| `usage_export` | 5 / час | пользователь ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §8) |
| `sync` | 6/час | источник |
| `expensive` (reindex, retry) | 10/час | инсталляция |
| `search` | 30/мин (утверждён 2026-11-25) | пользователь |
| `general` | 300/мин (`RATE_LIMIT_GENERAL_PER_MINUTE`); без health и `POST /chat/stream` | пользователь; без сессии — IP |

При превышении — `429 rate_limited` + `Retry-After`.

## 6. Frontend ↔ API (§10)

| Раздел UI (§10) | Группы endpoints |
|---|---|
| Login/Setup | `setup`, `auth` |
| Dashboard | `knowledge-bases`, `jobs`, `data-sources` (агрегаты) |
| Chat | `assistants`, `conversations`, `chat/stream`, `documents` (viewer) |
| Assistants | `assistants`, `providers`, `embedding-profiles`, `knowledge-bases` |
| Knowledge Bases | `knowledge-bases`, `groups`, `users` |
| Documents | `documents` |
| Data Sources | `data-sources` |
| Providers & Models | `providers`, `embedding-profiles` |
| Users & Groups | `users`, `groups` |
| Roles & Permissions | `roles` |
| Jobs/Sync | `jobs`, `data-sources` |
| Audit | `audit` |
| System Settings | `settings` (Application Settings), `system` (Instance Settings, только чтение) |

## 7. Открытые вопросы

1. Хранилище idempotency keys (PostgreSQL / Redis) — при добавлении `Idempotency-Key` в 1.x.
2. Пользовательские роли — после 1.0.
3. ~~Нужен ли endpoint скачивания оригинала документа~~ — решено для PDF: [ADR-032](adr/0032-original-pdf-viewing.md) (§2.11); другие форматы не отдаются.
4. Application Settings (`/settings`) — после 1.0 (восстановление пароля по email реализовано в 1.x,
   [ADR-027](adr/0027-password-reset-by-email.md)).

Решено: формат ошибок ([ADR-010](adr/0010-api-error-format.md)), пагинация ([ADR-014](adr/0014-list-pagination.md)),
создание пользователей ссылкой активации ([ADR-015](adr/0015-user-activation-links.md)), setup и системные настройки ([ADR-006](adr/0006-initial-setup-and-system-configuration.md)), доступ к
ассистентам ([ADR-005](adr/0005-assistant-access-model.md)), генерация и SSE-разрывы
([ADR-019](adr/0019-answer-generation-in-api-process.md)), сетевые ошибки провайдеров
([ADR-007](adr/0007-network-access-and-local-llm.md)), upload как Document Source
([ADR-008](adr/0008-unified-document-ingestion.md)).

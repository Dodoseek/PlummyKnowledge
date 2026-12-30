# CLAUDE.md — PlummyKnowledge

Основная рабочая инструкция Claude Code в этом репозитории. Основана на
[docs/PROJECT_BLUEPRINT.md](docs/PROJECT_BLUEPRINT.md) (§15 «Работа с Claude Code», §22 «Итоговые принципы») и
утверждённых [ADR](docs/adr/README.md).

## Проект

PlummyKnowledge — open-source **self-hosted** платформа корпоративной базы знаний с AI-интерфейсом: подключает
источники документов, индексирует их, даёт безопасный поиск и отвечает на вопросы с **проверяемыми цитатами**.
Лицензия — Apache License 2.0. Одна инсталляция принадлежит **одной** организации и работает на её серверах или в её
облаке: multi-tenancy, сущности Organization и `organization_id` нет ([ADR-012](docs/adr/0012-single-organization-deployment.md)).

**Текущее состояние:** Фазы 1–14 roadmap завершены, Фаза 15 реализована (Foundation, Bootstrap & Authentication, Users & RBAC, AI providers
& network policy, Local document ingestion, Retrieval & RAG evaluation, Knowledge Bases & Assistants, Chat UI &
streaming, Google Drive, Microsoft 365, Production deployment, Security hardening, Open-source release, OIDC SSO; Фаза 15 — Password reset by email, без релиза); выпущены релизы 0.1.0, 0.4.0, 0.5.0, 1.0.0, 1.0.1 и 1.1.0 (теги `v0.1.0`, `v0.4.0`, `v0.5.0`, `v1.0.0`, `v1.0.1`, `v1.1.0`; 0.2.0 и 0.3.0 отдельно не
выпускались). Backend:
FastAPI, Pydantic Settings, SQLAlchemy async, Alembic (`vector`/`citext`, users, activation tokens, groups,
RBAC-каталог и назначения ролей, sessions, audit_logs), Redis (rate limit, брокер Celery), health live/ready; Celery
worker с диагностической задачей; первоначальная настройка по bootstrap token и CLI `python -m plummy.cli`;
login/logout/me, свои сессии, смена пароля на серверных сессиях ([ADR-013](docs/adr/0013-auth-session-strategy.md));
`SecurityContext` и `require_permission`; API пользователей (создание ссылкой активации,
[ADR-015](docs/adr/0015-user-activation-links.md)), групп и ролей с защитой последнего администратора;
cursor-пагинация ([ADR-014](docs/adr/0014-list-pagination.md)); `GET /system/settings`. Фаза 4: шифрование секретов
с key ring вне БД ([ADR-016](docs/adr/0016-secret-encryption.md), CLI `secrets`), network allowlist в `CONFIG_FILE` и
`SafeHttpClient` ([ADR-007](docs/adr/0007-network-access-and-local-llm.md)), порты `LLMProvider`/`EmbeddingProvider`
и адаптеры OpenAI, Anthropic, Ollama, OpenAI-compatible (httpx, без SDK), API `providers`, моделей и
`embedding-profiles` с connection test. Фаза 5: хранение векторов ([ADR-017](docs/adr/0017-vector-storage.md)),
local storage с quarantine, KB с источником `upload`, upload документов, единый ingestion pipeline (стадии 2–7 —
`worker-ingestion` с Docling без сети и секретов, стадии 8–12 — `worker`: chunking, embeddings, атомарное
переключение версии), API `knowledge-bases`, `documents`, `jobs`, удаление с purge, Celery beat `scheduler`.
Frontend: React 18, Chakra UI, RTK Query, страницы `/setup`, `/login`, `/activate`, `/account`, `/admin/users`,
`/admin/groups`, `/forgot-password`, `/reset-password`, `/admin/providers`, `/admin/embedding-profiles`, `/admin/assistants`, `/admin/jobs`, `/admin/audit`, `/admin/mail`, `/assistants`,
`/knowledge-bases`,
`/knowledge-bases/:id`, `/chat`, `/viewer`, guard, выход; интерфейс на английском и русском — каталоги
`src/i18n/locales/<tag>.json`, язык пользователя в `users.locale` ([ADR-029](docs/adr/0029-interface-localization.md), Proposed).
CI (GitHub Actions), pre-commit (secret scan, lint), Dependabot. Фаза 6: FTS ([ADR-018](docs/adr/0018-full-text-search-configuration.md), миграции `0011`/`0012`),
hybrid retrieval (`application/retrieval`: vector + FTS, RRF, dedup, бюджет), context assembly и citation IDs
`c1…cn` с потоковой валидацией, `POST /knowledge-bases/{id}/search` и поиск на странице KB, evaluation
(`synthetic-v1`, `eval run`, baseline — [docs/evaluation/](docs/evaluation/README.md)). Фаза 7: управление KB (`PATCH`,
`DELETE` с purge, `/access`, `/reindex`), миграция `0013` и ассистенты с политикой доступа ADR-005
(`application/assistants/access.py`), CRUD `/assistants` с `availability`, страницы `/admin/assistants` и `/assistants`.
Фаза 8: генерация в процессе API ([ADR-019](docs/adr/0019-answer-generation-in-api-process.md): Redis-семафор,
stop-флаг, таймаут, heartbeat), миграция `0014`, `/conversations`, `POST /chat/stream` (SSE) и stop, viewer
`…/chunks/{cid}/view`, страницы `/chat` и `/viewer` (Markdown без сырого HTML и внешних изображений), E2E на
Playwright (`apps/e2e`, `compose.e2e.yaml`). Фаза 9 ([ADR-020](docs/adr/0020-google-drive-connector.md)): Google
Drive — миграции `0015`/`0016`, OAuth (state + PKCE, refresh token в vault), API `data-sources` (browse, validate,
sync, disconnect), адаптер Drive v3 за `DataSourceConnector`, sync engine (initial, incremental по Changes API,
reconciliation) в очереди `connectors`, scheduler, sync jobs в `/jobs?type=sync`, карточка «External sources» на
странице KB, E2E с фейковым Google (`deploy/e2e/fake_google.py`). Фаза 10
([ADR-021](docs/adr/0021-microsoft-365-connector.md)): Microsoft 365 — OAuth Entra ID одного tenant (PKCE, ротация
refresh token, отзыв только локальный), адаптер Graph за тем же `DataSourceConnector` (сайты, библиотеки, папки,
Delta Query), общий транспорт `connector_http.py`, выбор провайдера в «External sources», E2E с
`deploy/e2e/fake_microsoft.py`. Фаза 11 (завершена, [ADR-022](docs/adr/0022-s3-compatible-storage.md),
[ADR-023](docs/adr/0023-production-deployment.md)): S3 storage (SigV4 на httpx, versitygw), `compose.prod.yaml` с
Nginx/TLS/CSP, секретами файлами (`deploy/prod/init-secrets.sh`), `PROCESS_ROLE` и CI-smoke
(`deploy/prod/smoke/`); backup/restore (`deploy/scripts/`, CLI `maintenance`: объекты через `StorageProvider`,
повторное применение удалений после backup), restore drill и upgrade path с `v0.4.0` в CI; отмена jobs и
страница `/admin/jobs`; retention версий документов (последние 3 `outdated`). Фаза 12 (Security hardening, завершена; security gate — SECURITY_MODEL §19.1):
[ADR-024](docs/adr/0024-database-owner-and-runtime-roles.md) — владелец схемы (`plummy`, только `migrate`) и
runtime-роль сервисов (`plummy_app`, только DML, `audit_logs` append-only; права — `db grant-runtime`), retention
audit `maintenance prune-audit`; threat model пересмотрена (SECURITY_MODEL §17); инвентаризация маршрутов и
матрица ролей (`tests/route_inventory.py`, SECURITY_MODEL §3.6) — новый маршрут нужно внести в таблицу;
трассировка SC-01…SC-09 (`tests/security_scenarios.py`); враждебные файлы (`unsafe_content` при DTD в OOXML); общий
лимит `general`, сквозной тест логов, журнал аудита `GET /audit/events` и страница `/admin/audit`; Trivy для
образов production-стека (`deploy/scripts/scan-images.sh`, исключения — `deploy/trivy/`). Фаза 13 (Open-source release) завершена, release gate 1.0.0 пройден (SECURITY_MODEL §19.2), 1.0.0 выпущен: [ADR-025](docs/adr/0025-semver-and-contract-stability.md) — публичный контракт 1.x,
ломающие изменения только в major, deprecation, CHANGELOG; snapshot OpenAPI (`apps/backend/tests/contract/`) и проверка
совместимости `scripts/openapi_compat.py` — изменение API обновляет snapshot и API_CONTRACTS в том же коммите;
нереализованное в API_CONTRACTS помечено **Вне 1.0**. CHANGELOG и workflow GitHub Release — шаг 13.2; README на
английском с Mermaid-диаграммами и `README.ru.md` — 13.3 (ссылки публичных документов проверяет
`scripts/tests/test_public_docs.py`). Фаза 14 (OIDC SSO, [ADR-026](docs/adr/0026-oidc-single-sign-on.md), security gate — SECURITY_MODEL §19.3) завершена,
1.1.0 выпущен: вход через OpenID Connect provider (`auth/oidc/*`, `PASSWORD_LOGIN_ENABLED`, личности пользователя), E2E с
`deploy/e2e/fake_oidc.py`, руководство `docs/guides/sso.md`; образы redis и versitygw собираются из `deploy/redis`,
`deploy/versitygw` с обновлениями Alpine. Фаза 15 (сброс пароля по email,
[ADR-027](docs/adr/0027-password-reset-by-email.md)) реализована в `Unreleased`: исходящая почта через SMTP relay
(`SMTP_*`, назначение `mail` в allowlist, адаптер `infrastructure/mail/smtp.py`, CLI `mail check`), миграция `0019`
(`password_reset_tokens`), письмо отправляет worker очереди `mail`, маршруты `auth/password/reset-request|reset`,
страницы `/forgot-password` и `/reset-password`, E2E с `deploy/e2e/fake_smtp.py`. Пошаговый мастер установки и
настройки почты в БД ([ADR-028](docs/adr/0028-setup-wizard-and-mail-settings.md), `Unreleased`): миграция `0021`
(`mail_settings`, состояние мастера в `instance_state`), сервис `worker-mail` (общая задача `plummy.mail.send` с
шаблонами), маршруты `/setup/*` (организация → почта с обязательным тестовым письмом → администратор → код из
письма), `/mail/*` и страница `/admin/mail` (`system.mail.manage` + пароль администратора), приглашения письмом;
`SMTP_HOST` главнее настроек в БД; CLI `setup link` печатает ссылку на мастер; E2E проходит мастер в браузере. Учёт токенов и стоимости AI (Фаза 17, [ADR-031](docs/adr/0031-ai-usage-and-cost-accounting.md), `Unreleased`, backend):
миграции `0024`–`0027`, события `ai_usage_events` и агрегаты, прайс-лист и пересчёт, billing OpenAI/Anthropic по
admin-ключу (`infrastructure/integrations/billing/`), статистика `/usage/*` (`usage.read`) и `/me/usage/*`, лимиты
расходов `/usage/limits` (жёсткий лимит — `UsageLimitGuard` до вызова провайдера) и уведомления `/me/notifications`;
руководство `docs/guides/usage-and-costs.md`. OAuth-клиенты коннекторов в интерфейсе ([ADR-034](docs/adr/0034-connector-oauth-clients-in-database.md), `Unreleased`): миграция `0029` (`connector_settings`), право `system.connectors.manage`, маршруты `/connectors`, порт `SourceProviders` (клиенты и коннекторы строятся на каждый запрос, `GOOGLE_OAUTH_*`/`MICROSOFT_OAUTH_*` главнее), страница `/admin/connectors`; раздел администрирования в UI называется «Настройки». Названия диалогов от модели после первого ответа ([ADR-037](docs/adr/0037-generated-conversation-titles.md), `Unreleased`): миграция `0031` (`conversations.title_source`, операция учёта `conversation_title`), `application/chat/titles.py`, SSE-событие `conversation_title`. OCR скан-PDF ([ADR-035](docs/adr/0035-ocr-for-scanned-pdfs.md), `Unreleased`): RapidOCR на onnxruntime в `worker-ingestion` (ru+en, модели в образе), только для PDF со страницами без текстового слоя (`needs_ocr` → режим `ocr`), лимиты `ocr_max_pages`/`ocr_timeout_seconds`, коды `ocr_page_limit_exceeded`/`ocr_timeout`. Качество текста PDF ([ADR-036](docs/adr/0036-pdf-text-quality-and-reparsing.md), `Unreleased`): абзацы текстового слоя по геометрии строк, без колонтитулов и номеров страниц, склейка абзаца через страницу (`page_end`), overlap целыми предложениями (`structured/2`); миграция `0030` (`document_versions.extraction_revision`) — reindex заново разбирает PDF, прочитанный старой ревизией парсера (`EXTRACTION_REVISIONS`). Выбор модели в чате и индикатор лимитов ([ADR-038](docs/adr/0038-chat-model-choice-and-limit-indicator.md), `Unreleased`): миграция `0032` (`assistant_models`, `conversations.model_config_id`), `application/assistants/models.py` (модель только из списка ассистента, `422 model_not_allowed`), `GET /me/usage/limits`, `ChatModelBar` под полем ввода. Ответ дописывается без клиента ([ADR-039](docs/adr/0039-background-answer-generation.md), `Unreleased`): генерация — фоновая задача процесса API (`application/chat/background.py`), события в Redis Stream `plummy:chat:events:{run}` (порт `ChatEventLog`), SSE только читает его; `GET /chat/runs/{id}/stream` с `Last-Event-ID`, `409 generation_in_progress`, поля `generating` и `generation_run_id`, индикатор в боковом меню. Яндекс Диск ([ADR-040](docs/adr/0040-yandex-disk-connector.md), `Unreleased`): третий внешний источник `yandex_disk`, миграция `0033`, клиент OAuth только на `/admin/connectors` (без переменных окружения), отзыв через `device_id` на каждое подключение, завершение OAuth вводом кода со страницы Яндекса (`POST /data-sources/{id}/oauth/code`, `completion = code`, ADR-040 §1a), курсор — отпечаток `revision` Диска (при изменении — reconciliation), интервал по умолчанию 60 минут, `infrastructure/integrations/sources/yandex_*.py`, E2E с `deploy/e2e/fake_yandex.py`. Обновление инсталляций ([ADR-041](docs/adr/0041-upgrade-of-existing-installations.md), `Unreleased`): `deploy/scripts/upgrade.sh` (preflight в новых образах, backup, миграции, автоматический откат), CLI `upgrade check-path|notes|record-version`, миграция `0035` (`instance_state.installed_version`, аудит `system.upgraded`), образы релиза в GHCR с подписью cosign (`release.yml`, job `images`), проверка релизов `UPDATE_CHECK_ENABLED` (назначение egress `updates`, `GET /system/updates`, баннер на странице «Настройки»), CI job «Upgrade from the latest release». Смена embedding-профиля KB ([ADR-042](docs/adr/0042-switching-embedding-profile.md), `Unreleased`): миграция `0036`, `/embedding-migrations` (новые векторы рядом со старыми, атомарное переключение связанных KB и ассистентов, откат), `/embedding-profiles/{id}/vectors`. Локальная embedding-модель BGE-M3 ([ADR-043](docs/adr/0043-local-bge-m3-embeddings.md), `Unreleased`): необязательный сервис `embedding-service` (профиль Compose `local-embeddings`, ONNX Runtime на CPU, пакет `plummy/embedding_service`), миграция `0037` (`local_models`), скачивание по запросу администратора в очереди `models` (назначение egress `models`, фиксированные revision и SHA-256 в `domain/local_models.py`), загрузка в память по первому запросу и выгрузка по таймауту, маршруты `/settings/embedding-providers`, страница `/admin/embedding-providers`, E2E с `deploy/e2e/fake_hub.py`; GPU — отдельный этап. Application Settings ещё нет ([DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md)).
Не начинать Google OAuth, Microsoft Graph и сложный RAG до стабильного запуска каркаса.

## Приоритет источников

При противоречиях действует порядок:

1. Явные требования владельца проекта и согласованные архитектурные решения.
2. Утверждённые (Accepted) ADR — [docs/adr/](docs/adr/README.md).
3. `docs/` — продуктовые, архитектурные и технические спецификации.
4. Этот `CLAUDE.md`.
5. Глобальные инструкции AI-агента и общие предпочтения.

Глобальные инструкции не отменяют обязательные требования проекта (например, к тестированию). Если глобальная
инструкция конфликтует с требованием проекта — не выбирать молча: явно сообщить о конфликте владельцу в плане или
отчёте.

## Документы — читать перед задачей

| Документ | Когда читать |
|---|---|
| [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md) | Назначение, роли, сценарии, границы MVP, что отложено |
| [docs/PROJECT_BLUEPRINT.md](docs/PROJECT_BLUEPRINT.md) | Исходные требования; при сомнениях в scope |
| [docs/adr/](docs/adr/README.md) | Всегда перед изменением архитектуры, доступа, setup, сети, ingestion |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Слои, модули, интерфейсы, pipelines, конфигурация |
| [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) | Любые модели, миграции, запросы |
| [docs/API_CONTRACTS.md](docs/API_CONTRACTS.md) | Любые endpoints, DTO, SSE, frontend-интеграция |
| [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) | Auth, sessions, permissions, изоляция данных, uploads, секреты, сеть, LLM — практически всегда |
| [docs/DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md) | Порядок работ, security gate фазы, критерии выхода |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Compose, окружение, секреты, volumes, bootstrap, сеть |

Пометка **[Proposed]** в спецификациях = решение не утверждено. Не реализовывать его молча как окончательное:
указать в плане и получить согласование (или ADR).

## Процесс выполнения задачи (§15)

Для каждой задачи:

1. Изучить контекст и документацию (этот файл, релевантные docs и ADR).
2. Проверить существующую реализацию и тесты.
3. Сформировать план.
4. Перечислить файлы, которые будут изменены.
5. Указать риски и спорные решения. **Не писать код до согласования плана.**
6. Реализовать только согласованный scope.
7. Добавить тесты (см. «Тестирование»).
8. Запустить тесты, lint и typecheck, если они применимы.
9. Обновить документацию.
10. Подготовить отчёт: изменённые файлы, принятые решения, риски, ограничения, документы, которые нужно обновить.
    Каждая задача — **отдельный commit**.

Задачи должны быть ограниченными и иметь критерии готовности; не строить «всю платформу одним промптом» (§15).

## Работа с архитектурой

- Перед реализацией задачи изучать соответствующие документы и ADR.
- Не нарушать утверждённые ADR. При необходимости архитектурного изменения сначала предложить ADR (статус
  `Proposed`) и получить согласование.
- ADR обязателен **до** изменения framework, DB, queue, tenant model, auth/session strategy или публичного API (§15).
- Соблюдать модульный монолит ([ADR-002](docs/adr/0002-modular-monolith-and-layering.md)); не переходить к
  микросервисам без отдельного архитектурного решения.
- Слои: `domain` → `application` → `infrastructure`; входы — `api` и `workers`.
  - `domain` не импортирует FastAPI, Celery, SQLAlchemy, SDK OpenAI/Anthropic, Google/Microsoft SDK.
  - `application` зависит только от интерфейсов (ports); не связывать domain/application напрямую с SDK.
  - Бизнес-логика **не** в routers и **не** в Celery tasks; API и worker вызывают одни и те же use cases.
  - ORM entities не отдаются из API — только Pydantic DTO (§10).
- Не дублировать бизнес-логику между модулями.
- Не создавать новые абстракции без реальной необходимости. Провайдеры, парсеры, хранилища и коннекторы — только через
  существующие интерфейсы (`LLMProvider`, `EmbeddingProvider`, `ParserProvider`, `ChunkingStrategy`,
  `StorageProvider`, `DataSourceConnector`, `SafeHttpClient`).
- Один ingestion pipeline для всех источников ([ADR-008](docs/adr/0008-unified-document-ingestion.md)); один
  retrieval pipeline (§22). Долгие операции — только в Celery; jobs идемпотентны и наблюдаемы (§11).
- Не расширять MVP. Вне MVP (§2): автономные агенты с действиями, визуальный workflow builder, billing,
  multi-region, SAML/SCIM, полное наследование внешних document ACL, сложный OCR. Без подтверждённой стратегии —
  никакого billing и SaaS complexity (§14).

## Безопасность — не обходить никогда

- Никогда не обходить backend authorization; проверка прав — в каждом use case.
- Не доверять frontend permissions: frontend не является security boundary.
- Пользователь, роли и права — только из проверенной сессии (`SecurityContext`); от клиента не принимаются.
  Данные KB фильтруются по доступу пользователя, личные данные (диалоги, сессии) — по владельцу
  ([ADR-012](docs/adr/0012-single-organization-deployment.md), [ADR-013](docs/adr/0013-auth-session-strategy.md)).
- Не вводить multi-tenancy (`organizations`, `organization_id`, роли «платформы») без нового ADR.
- Не передавать недоступные документы в LLM: авторизация **до** retrieval и **до** передачи текста LLM; фильтры
  KB/document/version — в SQL; удалённые, failed и outdated версии не участвуют.
- Доступ к ассистенту — только при доступе ко всем его KB, проверка на каждом запросе; идентификаторы KB от frontend
  не принимаются ([ADR-005](docs/adr/0005-assistant-access-model.md)).
- Citation IDs выдаёт и валидирует backend; выдуманные ID отклоняются.
- Не логировать секреты, токены, пароли, содержимое документов и приватные prompts. Секреты шифруются до записи в БД,
  ключ — вне БД; в API секреты write-only.
- Не ослаблять SSRF-защиту ради удобства интеграций: все исходящие соединения — через `SafeHttpClient`; внутренние
  адреса — только через allowlist в Instance Settings ([ADR-007](docs/adr/0007-network-access-and-local-llm.md)).
- Первоначальная настройка — только с bootstrap token или через CLI на сервере
  ([ADR-006](docs/adr/0006-initial-setup-and-system-configuration.md)); Instance Settings не меняются через API.
- Считать документы недоверенным вводом; отделять инструкции от retrieved context; не помещать secrets в prompt.
- Не предоставлять LLM произвольные инструменты (tools) без отдельного архитектурного решения.
- Имена загруженных файлов никогда не используются как пути в storage.

## Работа с кодом

- Не изменять файлы вне scope задачи без необходимости.
- Не выполнять масштабный рефакторинг без согласования.
- Не добавлять и не обновлять зависимости без причины и обоснования.
- Не заменять существующие библиотеки новыми без ADR.
- Не создавать дублирующие сервисы, модели и компоненты.
- Сохранять обратную совместимость API, если она требуется существующими контрактами
  ([API_CONTRACTS.md §1.1](docs/API_CONTRACTS.md)).

## Тестирование (§12)

Тестирование — обязательная часть каждой функциональной задачи. Для каждой новой функциональности:

- позитивные тесты;
- негативные тесты;
- граничные случаи;
- сценарии ошибок;
- проверка авторизации, если задача связана с доступом к данным;
- проверка отсутствия доступа к чужим данным (KB без доступа, чужие диалоги и сессии);
- обновление существующих тестов, если поведение намеренно изменилось.

Нельзя считать задачу завершённой только потому, что код написан. Если тест невозможно запустить — явно сообщить
причину и не утверждать, что он пройден.

Уровни (§12): unit, integration, contract (AI providers, connectors), E2E, security, performance, recovery.
Обязательные негативные тесты: KB/document без доступа и чужой диалог недоступны; unauthorized chunks не попадают в LLM; revoked
sessions отклоняются; secrets не возвращаются; malicious filenames не выходят из storage; повторные jobs не дублируют
chunks; deleted docs не находятся; выдуманные citation IDs отклоняются. Контрольные сценарии SC-01…SC-09 —
[SECURITY_MODEL.md §18.1](docs/SECURITY_MODEL.md).

**Документационные задачи:** достаточно проверки ссылок, согласованности терминологии, структуры и отсутствия
противоречий. Не создавать программные тесты ради формального соблюдения правила.

## Технологии ([ADR-003](docs/adr/0003-technology-stack.md))

Backend: Python, FastAPI, SQLAlchemy 2.x async, Pydantic v2, Alembic · DB: PostgreSQL + pgvector ·
Jobs: Redis + Celery · Frontend: React 18, TypeScript (strict), Vite, Chakra UI 2.8+, Redux Toolkit, RTK Query ·
API: REST `/api/v1` + SSE · Parsing: Docling за `ParserProvider` · Storage: local FS / S3-compatible (MinIO) ·
Deploy: Docker, Docker Compose, Nginx · Quality: Ruff, mypy/pyright, ESLint, Prettier · Tests: Pytest, Vitest,
React Testing Library, Playwright.

## Структура репозитория (§4)

```text
apps/backend, apps/frontend
packages/{ai-providers,document-processing,retrieval,connectors}
deploy/{docker,compose,nginx}
docs/   PRODUCT_SPEC, PROJECT_BLUEPRINT, ARCHITECTURE, DATABASE_SCHEMA, API_CONTRACTS,
        SECURITY_MODEL, DEVELOPMENT_ROADMAP, DEPLOYMENT, adr/
scripts, .githooks, .github/workflows
CLAUDE.md, VERSION, README.md, LICENSE, NOTICE, CONTRIBUTING.md, SECURITY.md
```

## Версионирование ([ADR-009](docs/adr/0009-automatic-versioning.md))

- Версия — в файле `VERSION`; каждый коммит автоматически повышает её (`0.1.0-dev.N` → `0.1.0-dev.N+1`) через
  `.githooks/pre-commit`.
- Не редактировать `VERSION` вручную и не обходить hook (`--no-verify`) без явной просьбы владельца.
- Релиз и смена целевой версии — только по решению владельца: `python3 scripts/version.py release`,
  `python3 scripts/version.py set <version>`.
- [ADR-025](docs/adr/0025-semver-and-contract-stability.md): изменение, заметное администратору, пользователю или
  интегратору, дополняет раздел `Unreleased` в [CHANGELOG.md](CHANGELOG.md) (Keep a Changelog) в том же коммите;
  `release` переносит его в раздел версии и отказывает, если он пуст; пуш тега создаёт GitHub Release
  (`.github/workflows/release.yml`).

## Команды

Уже доступны:

```bash
sh scripts/setup-git-hooks.sh          # один раз на клон: hooks и merge-driver версии
python3 scripts/version.py show        # текущая версия
python3 scripts/version.py check       # VERSION валиден и больше, чем в HEAD~1
python3 scripts/version.py release     # релиз X.Y.Z + CHANGELOG + тег vX.Y.Z (только по решению владельца)
python3 scripts/version.py notes X.Y.Z # раздел CHANGELOG релиза (текст GitHub Release)
```

Среда разработки (из корня репозитория):

```bash
docker compose up --build                                   # postgres, redis, migrate, backend, workers, scheduler, frontend
docker compose exec backend pytest                          # backend: unit + API + integration
docker compose exec backend ruff check src tests alembic    # backend lint
docker compose exec backend ruff format --check src tests alembic
docker compose exec backend mypy                            # backend typecheck (strict)
docker compose run --rm migrate                             # alembic upgrade head
```

Новая миграция создаётся локально (в контейнере `alembic/` смонтирован read-only):
`cd apps/backend && uv run alembic revision -m "..."`.

Frontend (в `apps/frontend`, Node ^20.19 / ^22.13 / >=24, npm из `packageManager` — 11.21.2; `.npmrc` с
`engine-strict` отклоняет npm 10; `package-lock.json` обновлять только этой версией npm):

```bash
npm ci && npm test && npm run lint && npm run typecheck && npm run format:check && npm run build
```

Backend локально без Docker (в `apps/backend`): `uv sync` и `uv run pytest` (integration-тесты пропускаются без
`DATABASE_URL`/`REDIS_URL`), `uv run ruff check .`, `uv run mypy`.

CLI на сервере (dev — в контейнере `migrate`, подробности — [DEPLOYMENT.md §6](docs/DEPLOYMENT.md)):

```bash
docker compose run --rm migrate cat /var/lib/plummy/bootstrap/setup-token        # прочитать setup token
docker compose run --rm migrate python -m plummy.cli setup status
docker compose exec backend python -m plummy.cli oidc check                      # discovery IdP (ADR-026)
docker compose exec backend python -m plummy.cli mail check --send-to you@example.com  # SMTP relay (ADR-027)
docker compose run --rm migrate python -m plummy.cli setup init-token --rotate   # новый токен
docker compose run --rm -it migrate python -m plummy.cli admin reset-password --email admin@example.com
```

Worker и проверки репозитория:

```bash
docker compose exec worker python -m plummy.cli worker check   # задача до worker и обратно
docker compose restart worker worker-mail worker-ingestion scheduler  # после изменения кода (нет auto-reload)
docker compose up -d --build frontend                          # после изменения package-lock.json
docker compose build worker-ingestion                          # образ с Docling и моделями (~4 ГБ)
docker compose run --rm --no-deps worker-ingestion pytest -p no:cacheprovider tests/ingestion tests/unit/test_isolated_parser.py
python3 scripts/check_secrets.py                               # secret scan всех tracked-файлов
sh deploy/scripts/scan-images.sh                               # Trivy: образы compose.prod.yaml (нужно окружение prod)
python3 -m unittest discover -s scripts/tests                  # тесты scripts/
docker compose run --rm --no-deps -v "$PWD/apps/backend:/work" -w /work -e UPDATE_OPENAPI_SNAPSHOT=1 backend pytest tests/contract/test_openapi_snapshot.py  # обновить snapshot OpenAPI (tests в контейнере read-only)
python3 scripts/openapi_compat.py --against-release            # ломающие изменения API против последнего релиза
```

Обновление production-стека ([docs/guides/upgrade.md](docs/guides/upgrade.md), ADR-041):

```bash
sudo sh deploy/scripts/upgrade.sh X.Y.Z --backup-dir /srv/plummy-backups   # --check — только preflight и заметки
```

Backup и restore production-стека ([DEPLOYMENT.md §10](docs/DEPLOYMENT.md)):

```bash
sh deploy/scripts/backup.sh /srv/plummy-backups
docker compose -f compose.prod.yaml --env-file deploy/prod/.env exec -T backend python -m plummy.cli \
  maintenance export-deletions --since <dump_started_at> --output - > deletions.json   # на исходной инсталляции
sh deploy/scripts/restore.sh /srv/plummy-backups/plummy-<время> --deletions deletions.json
```

Демо без API-ключей (`compose.demo.yaml`: фейковая модель, примеры документов, `deploy/demo/seed.py`; job CI «Demo»):

```bash
docker compose -p plummy-demo -f compose.yaml -f compose.demo.yaml --profile demo up --build --detach --wait
docker compose -p plummy-demo -f compose.yaml -f compose.demo.yaml --profile demo down --volumes
```

Оценка retrieval ([docs/evaluation/](docs/evaluation/README.md); индексация набора расходует токены
embedding-провайдера):

```bash
docker compose exec backend python -m plummy.cli eval run --dataset /app/evaluation/datasets/synthetic-v1 \
  --email admin@example.com --embedding-profile <profile-id> --output /tmp/report.json
```

Секреты ([ADR-016](docs/adr/0016-secret-encryption.md), dev — в контейнере `migrate`):

```bash
docker compose run --rm migrate python -m plummy.cli secrets status         # записи по key_id
docker compose run --rm migrate python -m plummy.cli secrets rotate         # перешифровать на primary
docker compose run --rm migrate python -m plummy.cli secrets generate-key   # новая запись key ring (печатает ключ)
```

Роли БД ([ADR-024](docs/adr/0024-database-owner-and-runtime-roles.md); `migrate` — владелец схемы, остальные
сервисы — runtime-роль; `worker-ingestion` — роль `plummy_ingest` и пользователь Redis `ingestion`,
[ADR-033](docs/adr/0033-ingestion-database-role-and-redis-user.md)):

```bash
docker compose run --rm migrate python -m plummy.cli db grant-runtime                  # права runtime-роли (migrate делает сам)
docker compose run --rm migrate python -m plummy.cli maintenance prune-audit --dry-run # retention audit (таймер хоста)
sh deploy/scripts/split-db-roles.sh                                                    # однократно для БД до 0.5.0 / ADR-033
# dev-volume до ADR-033 (иначе migrate: role "plummy_ingest" does not exist):
printf plummy_app_dev_password > /tmp/rt; printf plummy_ingest_dev_password > /tmp/ig
COMPOSE_FILE=compose.yaml PLUMMY_DB_RUNTIME_PASSWORD_FILE=/tmp/rt PLUMMY_DB_INGESTION_PASSWORD_FILE=/tmp/ig sh deploy/scripts/split-db-roles.sh
```

Локальная BGE-M3 ([docs/guides/local-models.md](docs/guides/local-models.md)); тесты сервиса идут без сети и настоящих весов:

```bash
docker compose --profile local-embeddings up -d --build                                  # dev-стек с embedding-service
docker compose --profile local-embeddings run --rm --no-deps embedding-service pytest -p no:cacheprovider tests/embedding_service
LIVE_MODEL_HUB_TESTS=1 uv run pytest -m live tests/contract/test_model_hub_live.py       # apps/backend: 18 МБ с Hugging Face
```

Живые contract tests провайдеров (тратят токены, в CI не запускаются; в `apps/backend`):
`LIVE_PROVIDER_TESTS=1 ANTHROPIC_API_KEY=… OPENAI_API_KEY=… OPENAI_TEST_MODEL=… uv run pytest -m live`.

`.githooks/pre-commit`: secret scan staged-строк → ruff/prettier/eslint staged-файлов (если `uv`/`node_modules`
есть; `PLUMMY_SKIP_LINT=1` — пропустить lint один раз) → bump `VERSION`. CI — `.github/workflows/ci.yml`: те же
проверки на Compose-стеке, `pip-audit`, `npm audit`, dependency review в PR.

E2E (Playwright, `apps/e2e`): отдельный Compose-проект без опубликованных портов, фейковый OpenAI-compatible
провайдер (`deploy/e2e/fake_llm.py`) в allowlist тестового `CONFIG_FILE`; global setup создаёт первого
администратора на свежем стеке и всё остальное — через API:

```bash
export COMPOSE_PROJECT_NAME=plummy-e2e COMPOSE_FILE=compose.yaml:compose.e2e.yaml COMPOSE_PROFILES=e2e
docker compose up --build --detach --wait backend worker worker-mail worker-ingestion scheduler frontend fake-llm fake-google fake-microsoft fake-yandex fake-oidc fake-smtp fake-hub embedding-service
docker compose run --rm -T e2e                                  # tsc + playwright test (Chromium)
docker compose down --volumes
```

**Не выдумывать команды** — сверяться с фактическими конфигурациями в репозитории.

## Definition of Done (§12)

- [ ] Требования и permissions описаны
- [ ] Миграции проверены (чистая БД и upgrade path)
- [ ] Реализация завершена в рамках согласованного scope
- [ ] Unit/integration tests добавлены (позитивные, негативные, граничные, ошибки, изоляция данных)
- [ ] Ошибки и пустые состояния обработаны
- [ ] Audit/observability учтены
- [ ] Документация обновлена
- [ ] Security review выполнен
- [ ] Lint, typecheck и CI проходят

## Шаблон задачи (§15)

> Ты работаешь над PlummyKnowledge. Прочитай CLAUDE.md и релевантные документы. Изучи существующий код. Сначала
> предложи план файлов и изменений, не пиши код до согласования. Реализуй только конкретную задачу. Не добавляй
> зависимости без обоснования; не помещай бизнес-логику в routers; не связывай domain/application напрямую с SDK;
> не обходи permission checks; не логируй secrets. Добавь позитивные и негативные тесты. После реализации запусти
> тесты, lint и typecheck, перечисли изменённые файлы, решения, риски и документы, которые нужно обновить.

## Ориентир: вертикальный срез ядра (§22)

Docker Compose → login → provider config → upload PDF → parse → chunk → embed → retrieve → streamed answer →
verified citation. Сначала работающий end-to-end сценарий, затем расширение.

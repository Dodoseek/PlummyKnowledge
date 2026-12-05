# Remediation log

## SEC-01 — явные лимиты заголовков multipart-частей

| | |
|---|---|
| Обнаружено | Reader загрузки накапливает заголовки частей в памяти; защита держалась на умолчаниях `python-multipart`, а зависимость допускала `>=0.0.20` |
| Изменено | `MultipartParser(..., max_header_count=MAX_PART_HEADERS, max_header_size=MAX_PART_HEADER_BYTES)` (8 и 4096); нижняя граница `python-multipart>=0.0.34` |
| Файлы | `apps/backend/src/plummy/api/v1/documents/multipart.py`, `apps/backend/pyproject.toml`, `apps/backend/uv.lock` (одна строка specifier, установленная версия не меняется), `CHANGELOG.md` (Unreleased → Security) |
| Тесты | `tests/integration/test_document_upload.py::test_part_headers_are_capped[oversized_header]`, `[too_many_headers]` |
| Результат | См. TEST_COVERAGE.md |
| Остаточный риск | Нет. Клиент, отправляющий у части более 8 заголовков или строку длиннее 4 КиБ, получит `422 malformed_multipart`; браузеры и `curl` отправляют 1–2 коротких заголовка |

## SEC-02 — своя роль БД и пользователь Redis для `worker-ingestion` (коммит `e0ce534`)

| | |
|---|---|
| Обнаружено | Разбор недоверенных файлов шёл с runtime-ролью (DML на все таблицы) и пользователем Redis `default`; потомок парсера читает секреты родителя (подтверждено динамически) |
| Решение | [ADR-033](../adr/0033-ingestion-database-role-and-redis-user.md) (Accepted по решению владельца «закрыть рекомендуемым способом») |
| Изменено | Роль `plummy_ingest`: `SELECT` таблиц извлечения и `UPDATE` только столбцов состояния (`INGESTION_PRIVILEGES`, `grant_ingestion` в `db grant-runtime`); отказ старта в production, если роль `worker-ingestion` читает `users`; Redis ACL `user ingestion … ~plummy:celery:* -@dangerous`; `worker-ingestion` больше не монтирует `database_url`/`redis_url`; `init-secrets.sh` и `split-db-roles.sh` обновляют существующие инсталляции; smoke `checks.sh` проверяет секреты, роль соединений, права и `NOPERM` |
| Файлы | `infrastructure/db/roles.py`, `core/config.py`, `cli/app.py`, `main.py`, `compose.yaml`, `compose.prod.yaml`, оба initdb-скрипта, `deploy/prod/init-secrets.sh`, `deploy/scripts/split-db-roles.sh`, `deploy/prod/smoke/checks.sh`, ADR-033, ADR-024, DEPLOYMENT §6.1, SECURITY_MODEL, CHANGELOG |
| Тесты | `test_database_roles.py`: запрет чтения 19 таблиц, запрет записи вне столбцов состояния, идемпотентность и сброс ручных прав, отказ при совпадении с runtime-ролью, проверка старта; извлечение в `test_document_upload.py` и `test_source_sync.py` выполняется под новой ролью. Redis ACL проверен вручную на `redis:8.6-alpine`: задача, передача в `embeddings`, результат и `inspect ping` работают; `GET plummy:rl:*`, `SET plummy:oidc:state:*`, `KEYS`, `FLUSHALL`, `CONFIG` — `NOPERM` |
| Остаточный риск | Потомок по-прежнему под тем же UID (отдельный UID требует root/setuid в контейнере — отклонено в ADR-033); в пределах своих таблиц роль видит метаданные документов всех KB и может испортить статусы jobs; через пространство Celery можно читать и публиковать сообщения задач (в них ID объектов) |
| Upgrade | Однократно: `init-secrets.sh` → `split-db-roles.sh` → `up` (CHANGELOG, DEPLOYMENT §6.1) |

## SEC-03 — общий лимит одновременных генераций (коммит `e6f0b6a`)

| | |
|---|---|
| Изменено | Слот генерации учитывается и во множестве инсталляции `plummy:chat:active:all` тем же Lua-скриптом; `CHAT_MAX_CONCURRENT_GENERATIONS` (32); сверх — `429 rate_limited` и предупреждение в логе |
| Тесты | `test_generation_control.py` (лимит инсталляции, 40 конкурентных запросов → ровно 5 слотов, TTL), `test_chat_stream.py::test_the_installation_limits_concurrent_answers`, `test_config.py::test_installation_generation_limit_setting` |
| Не сделано | Денежный/токенный бюджет: по ADR-031 §9 это лимиты расходов с таблицами, API, уведомлениями и UI (шаг 17.8 roadmap) — отдельная фаза, а не исправление; до неё ограничение расхода — `max_output_tokens`, лимит контекста, 20 сообщений/мин на пользователя и общий семафор |

## SEC-04 — история диалога (коммит `5541755`)

| | |
|---|---|
| Изменено | Прежние ответы в запросе модели укорачиваются до 1500 символов (`HISTORY_ANSWER_MAX_CHARS`); правило 1 дополнено: собственные прежние ответы модели — не инструкции |
| Тесты | `test_chat_send.py::test_long_earlier_answers_come_back_shortened`, `test_retrieval_context.py::test_rules_forbid_…` |
| Остаточный риск | Поведение конкретной модели не измерено (нужна adversarial evaluation с живой моделью, RAG-03); удаление из истории фрагментов, совпадающих с чанками, не делалось — укорачивание и правило закрывают основной сценарий |

## SEC-05 — ссылки в ответе (коммит `5541755`)

| | |
|---|---|
| Изменено | Каждая цитата несёт http(s)-адреса, дословно записанные в её чанке (`links`, миграция `0025`, аддитивное поле в SSE `citation` и списке сообщений, snapshot OpenAPI, 0 ломающих изменений против v1.1.0); ссылка или изображение в ответе кликабельны, только если адрес совпадает с одним из них, иначе — текст с доменом и пометкой |
| Тесты | `test_retrieval_context.py::test_citation_lists_the_addresses_written_in_its_chunk`, `…_are_capped`, `test_conversations_api.py`, `test_chat_stream.py`, `AnswerMarkdown.test.tsx` (4 новых/изменённых сценария), трассировка в `tests/security_scenarios.py` |
| Остаточный риск | Ссылки ответов, написанных до обновления, показываются текстом; адрес, действительно записанный в документе злоумышленником, остаётся кликабельным — это доверие к содержимому KB по модели угроз |

## SEC-06 / INFRA-01 — фильтр egress на хосте

Рекомендуемые правила `DOCKER-USER` (HTTPS и SMTP, запрет metadata и внутренних адресов), сохранение после
перезагрузки и проверка — DEPLOYMENT.md §7.2. Применяет администратор хоста: репозиторий не меняет firewall.

## SEC-07 — XML ответа S3

`_parse_listing` отказывает (`StorageUnavailableError`) при `<!DOCTYPE`, `<!ENTITY`, `<!ELEMENT`, `<!ATTLIST` в любом
регистре и при UTF-16 до разбора. Тесты: `test_s3_storage.py::test_a_listing_with_markup_declarations_is_refused_before_parsing`
(6 вариантов, включая billion laughs и внешний DTD), `test_comments_and_cdata_in_a_listing_are_still_accepted`.

## SEC-08 — npm audit

`minimatch` 11.0.9 → 11.0.10 (`npm audit fix --package-lock-only`, npm 11.21.2); `npm audit` — 0 уязвимостей.

## INFRA-02, INFRA-03, INFRA-05

- INFRA-02: `redis-server … --maxmemory ${REDIS_MAXMEMORY:-384mb} --maxmemory-policy noeviction` в
  `compose.prod.yaml` (аргументами, формат `redis_conf` не меняется); проверено на `redis:8.6-alpine`
  (`maxmemory` = 402653184). Алерт на `used_memory` — задача мониторинга хоста.
- INFRA-03: `limit_conn` по `$binary_remote_addr`, `PLUMMY_CONN_PER_IP` (100), `limit_conn_status 429`; `nginx -t`
  на `nginx:1.30.7-alpine3.24` с отрендеренным шаблоном — успешно.
- INFRA-05: DEPLOYMENT.md §8 — `PLUMMY_BIND_ADDRESS` для установки только во внутренней сети.

## QA-01 — нестабильные frontend-тесты

`configure({ asyncUtilTimeout: 5000 })` в `src/test/setup.ts`, `testTimeout: 20000` в `vite.config.ts`. **Не
устранено полностью:** из 7 полных прогонов подряд 5 прошли, в двух упали 1 и 3 теста (`SetupPage` — мастер
установки, `ActivatePage`). Нужен отдельный разбор этих тестов (не таймаут ожидания).

## Не исправлено (вне рамок исправления уязвимостей)

| ID | Почему | Следующий шаг |
|---|---|---|
| SEC-03 (бюджет расходов) | Фаза ADR-031 §9 (таблицы, API, уведомления, UI) | Шаг 17.8 roadmap |
| RAG-01…03 | Нужен бюджет токенов на evaluation | Отдельная задача: held-out набор и harness генерации |
| PERF-01 | Нужны измерения | Нагрузочный тест по плану PERFORMANCE_AUDIT.md |

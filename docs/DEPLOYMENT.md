# PlummyKnowledge — Deployment

| | |
|---|---|
| Статус | v1.0 — среда разработки, первоначальная настройка (Фазы 1–3, §0, §6) и production-стек (шаг 11.2, §1–§2, §4–§5, §7.1, §8), обновление и backup/restore (шаг 11.3, §9–§10) реализованы |
| Источник | [PROJECT_BLUEPRINT.md](PROJECT_BLUEPRINT.md) §3, §5, §8, §11, §13 (Фазы 1, 11) |
| Решения | [ADR-006](adr/0006-initial-setup-and-system-configuration.md), [ADR-007](adr/0007-network-access-and-local-llm.md), [ADR-011](adr/0011-database-roles-and-extensions.md), [ADR-024](adr/0024-database-owner-and-runtime-roles.md), [ADR-013](adr/0013-auth-session-strategy.md), [ADR-022](adr/0022-s3-compatible-storage.md), [ADR-023](adr/0023-production-deployment.md) |
| Связанные документы | [ARCHITECTURE.md §4, §10, §12](ARCHITECTURE.md), [SECURITY_MODEL.md](SECURITY_MODEL.md) |

Руководства администратора на английском — [docs/guides/](guides/README.md); этот документ — их справочная основа.
Разделы §0–§2, §4–§6, §7.1 и §8 описывают то, что реализовано. Остальные имена переменных и CLI-команд, помеченные
**[Proposed]**, фиксируются при реализации соответствующих шагов и обновляются здесь.

## 0. Среда разработки (реализовано, Фаза 1)

Запуск из корня репозитория: `docker compose up --build` (файл `compose.yaml`, `.env` не обязателен).

| Сервис | Образ / сборка | Назначение | Порты на хосте | Сети |
|---|---|---|---|---|
| `postgres` | `pgvector/pgvector:0.8.7-pg17` | PostgreSQL 17 + pgvector | — | `data` |
| `redis` | `redis:8.12-alpine` | Redis (AOF) | — | `data` |
| `migrate` | `apps/backend/Dockerfile` (`dev`) | Одноразово: `python -m plummy.cli secrets init-keyring` (только dev, §4), `alembic upgrade head`, затем `python -m plummy.cli setup init-token` (§6); API стартует только после успешного завершения | — | `data` |
| `backend` | `apps/backend/Dockerfile` (`dev`) | FastAPI, `uvicorn --reload`; healthcheck = `/api/v1/health/ready` | `127.0.0.1:8000` | `data`, `edge`, `embeddings` |
| `worker` | `apps/backend/Dockerfile` (`dev`) | Celery worker, очереди `default`, `embeddings`, `maintenance`, `connectors`, `models` (стадии 8–12 ingestion, purge, cleanup, синхронизация внешних источников — ADR-020, файлы локальной модели — ADR-043); healthcheck = `celery inspect ping`. Вызывает embedding-провайдеров и Google Drive, поэтому в сети `edge` (каждое соединение — через `SafeHttpClient`, ADR-007). Изменения кода — `docker compose restart worker` (без auto-reload) | — | `data`, `edge` |
| `worker-mail` | `apps/backend/Dockerfile` (`dev`) | Celery worker, только очередь `mail` ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md) §4): все исходящие письма (сброс пароля, код подтверждения мастера установки, приглашения, уведомления), чтобы письмо не ждало embeddings и синхронизацию; healthcheck = `celery inspect ping` (`mail@<host>`). Пароль relay — из vault (key ring, только чтение) или `SMTP_*`. `docker compose restart worker-mail` после изменения кода | — | `data`, `edge` |
| `worker-ingestion` | `apps/backend/Dockerfile` (`ingestion-dev`: образ с Docling, его моделями и моделями OCR RapidOCR, ~4,2 ГБ) | Celery worker, только очередь `ingestion` (стадии 2–7: проверки, тип, безопасность файла, storage, parsing), concurrency 1; parser — в дочернем процессе с timeout и rlimits; `mem_limit` = `INGESTION_MEMORY_LIMIT` (по умолчанию `4g`). Без key ring, секретов провайдеров и setup token. `docker compose restart worker-ingestion` после изменения кода | — | `data` |
| `scheduler` | `apps/backend/Dockerfile` (`dev`) | Celery beat, ровно один экземпляр: cleanup quarantine (1 ч), повторная публикация `queued` jobs, не дошедших до брокера (5 мин), sweep удалённых документов для purge (10 мин), sweep чата — зависшие `streaming`-ответы и удалённые диалоги (5 мин), планировщик синхронизации источников (1 мин: sync jobs по `next_sync_at`, раз в сутки reconciliation, повтор потерянных и зависших jobs) — в очередь `maintenance`. Только Redis; файл состояния расписания временный (`/tmp`) | — | `data` |
| `s3` | `versity/versitygw:v1.11.0` | S3-совместимый сервер (backend `posix` на volume `s3-data`) только для integration-тестов S3-адаптера (`S3_TEST_URL` у `backend`); dev-стек хранит документы локально | — | `data` |
| `embedding-service` | `apps/backend/Dockerfile` (`embeddings-dev`) | Необязательная локальная модель BGE-M3 ([ADR-043](adr/0043-local-bge-m3-embeddings.md)), только с `--profile local-embeddings` (§7.3a); healthcheck = `/health` | — | `embeddings` |
| `frontend` | `apps/frontend/Dockerfile` (`dev`) | Vite dev server; `/api` проксируется на `backend` (same-origin, без CORS) | `127.0.0.1:5173` | `edge` |

- Сеть `data` — `internal: true`; порты PostgreSQL и Redis не публикуются. Учётные данные БД в `compose.yaml` —
  только для разработки (значения по умолчанию, переопределяются через `.env`).
- Роли PostgreSQL ([ADR-011](adr/0011-database-roles-and-extensions.md),
  [ADR-024](adr/0024-database-owner-and-runtime-roles.md)): суперпользователь `postgres` (`POSTGRES_PASSWORD`)
  используется только init-скриптом `deploy/postgres/initdb` при создании volume. Скрипт создаёт владельца схемы
  `PLUMMY_DB_USER` (без `SUPERUSER`; `CREATEDB` — только для integration-тестов) и его БД `PLUMMY_DB_NAME`,
  runtime-роль `PLUMMY_DB_RUNTIME_USER` (`plummy_app`, без собственных прав), роль разбора документов
  `PLUMMY_DB_INGESTION_USER` (`plummy_ingest`, [ADR-033](adr/0033-ingestion-database-role-and-redis-user.md)) и устанавливает расширения из
  `deploy/postgres/extensions.sql`. `migrate` подключается владельцем и выдаёт runtime-роли права
  (`db grant-runtime`, вместе с ролью `plummy_ingest`); `backend` и workers — под runtime-ролью, `worker-ingestion`
  — под `plummy_ingest`. Integration-тесты создают и мигрируют БД владельцем
  (`TEST_OWNER_DATABASE_URL` у `backend`, только dev), а приложение в тестах работает под runtime-ролью. Volume,
  созданный до ADR-024, получает runtime-роль командой
  `COMPOSE_FILE=compose.yaml PLUMMY_DB_RUNTIME_PASSWORD_FILE=<файл с plummy_app_dev_password> sh deploy/scripts/split-db-roles.sh`
  или пересоздаётся (`docker compose down -v`). Volume, созданный до ADR-033, так же получает роль `plummy_ingest`
  (скрипт создаёт недостающие роли; для dev задать ещё `PLUMMY_DB_INGESTION_PASSWORD_FILE=<файл с
  plummy_ingest_dev_password>`) — иначе `migrate` останавливается с ошибкой «role does not exist».
- `backend` (dev) перед `uvicorn --reload` выполняет `python -m plummy.check_config`: при невалидной конфигурации
  контейнер завершается с кодом 1 и не перезапускается (как `prod`-таргет).
- Volumes: `postgres-data`, `redis-data`, `bootstrap-data` (файл setup token; монтируется только в `migrate`, не в
  `backend`), `secrets-data` (key ring секретов; `migrate` — запись, `backend`, `worker` и `worker-mail` — только чтение; в
  `worker-ingestion` и `scheduler` не монтируется), `storage-data` (оригиналы и quarantine; `backend`, `worker`,
  `worker-ingestion`), `embedding-models` (файлы локальной модели; `worker` — запись, `embedding-service` — только
  чтение). Исходный код монтируется read-only (`src`, `alembic`, `tests`).
- `backend` (dev) доверяет `X-Forwarded-For` от Vite-прокси (`FORWARDED_ALLOW_IPS=*`, только разработка): по нему
  считаются лимиты попыток входа. В production доверенным прокси настраивается только Nginx.
- Dockerfile backend содержит таргеты `dev` и `prod` (non-root, только runtime-зависимости); Dockerfile frontend —
  `dev`, `build` и `dist` (статические файлы для Nginx Фазы 11). Контекст сборки — корень репозитория (файл
  `VERSION`, ADR-009).
- Миграции не выполняются при старте API; readiness возвращает `503`, пока ревизия БД не совпадает с head.
- Celery ([ARCHITECTURE.md §3](ARCHITECTURE.md)): брокер и хранилище результатов — тот же Redis, ключи с префиксом
  `plummy:celery:`, только JSON (pickle отклоняется), результаты хранятся 24 ч, `acks_late`. Состояние задач в Redis —
  не источник истины: состояние ingestion jobs хранится в PostgreSQL (`ingestion_jobs`). Проверка worker:
  `docker compose exec worker python -m plummy.cli worker check [--simulate-failures N]`.
- Requeue находит только jobs, которые не дошли до брокера (`queued` без `celery_task_id`); сообщение, потерянное
  внутри Redis после публикации, не обнаруживается: такой job остаётся `queued` (reindex возвращает его же, retry
  принимает только `failed`/`dead`), автоматического восстановления пока нет. Redis хранит данные в AOF.
- Production-стек (Nginx/TLS, встроенный S3, секреты файлами) — `compose.prod.yaml`, §1–§2, §8.

**Переменные окружения backend (реализовано).** Имена утверждены в задаче Фазы 1 и заменяют предложенные ниже
`PLUMMY_ENV`, `PLUMMY_LOG_LEVEL`, `PLUMMY_DATABASE_URL_FILE`, `PLUMMY_REDIS_URL_FILE`, `PLUMMY_DB_POOL_SIZE`,
`PLUMMY_CORS_ORIGINS`.

| Переменная | Значение по умолчанию | Описание |
|---|---|---|
| `APP_ENV` | `production` | `development` \| `test` \| `production`; без значения — самый строгий режим |
| `APP_DEBUG` | `false` | В `production` запрещено `true` |
| `LOG_LEVEL` | `INFO` | `DEBUG`…`CRITICAL`; логи — JSON в stdout, SQL-логирование отключено |
| `SECRET_KEY` / `SECRET_KEY_FILE` | — | ≥ 32 символов; обязателен в `production` для `PROCESS_ROLE` `api`/`worker`; в `development`/`test` без значения генерируется временный ключ |
| `PROCESS_ROLE` | `api` | `api` \| `worker` \| `ingestion` \| `scheduler` \| `migrate` (шаг 11.2): в `production` `SECRET_KEY`, `PUBLIC_URL` и `SECRETS_KEYRING_FILE` обязательны только для `api` и `worker`; `APP_DEBUG=false`, `SESSION_COOKIE_SECURE=true` и `https` в `PUBLIC_URL` — для всех ролей |
| `DATABASE_URL` / `DATABASE_URL_FILE` | — (обязателен) | `postgresql+asyncpg://…` |
| `REDIS_URL` / `REDIS_URL_FILE` | — (обязателен) | `redis://…` или `rediss://…` |
| `CORS_ORIGINS` | пусто (CORS выключен) | Список origins через запятую; `*`, пути и credentials отклоняются; в `production` — только `https` (шаг 12.5) |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | `5`, `5` | Ограничение пула соединений на процесс (§11) |
| `API_DOCS_ENABLED` | вкл., кроме `production` | Swagger UI `/api/v1/docs` загружает JS/CSS с публичного CDN, поэтому в `production` выключен; `true` включает явно. `/api/v1/openapi.json` доступен всегда |
| `PUBLIC_URL` | — (обязателен в `production`, только `https`) | Origin web-интерфейса. Небезопасные запросы (`POST`/`PUT`/`PATCH`/`DELETE`) принимаются только с `Origin`/`Referer` из `PUBLIC_URL` или `CORS_ORIGINS` (ADR-013). Dev compose: `http://localhost:5173` |
| `SESSION_COOKIE_SECURE` | `true` (обязательно в `production`) | `true` → cookie `__Host-pk_session` с `Secure`; `false` → `pk_session` без `Secure` (только HTTP-разработка; dev compose задаёт `false`) |
| `SESSION_IDLE_TTL` | `86400` (24 ч) | Срок простоя сессии: секунды или ISO 8601 (`PT24H`); от 5 мин до 30 дней |
| `SESSION_ABSOLUTE_TTL` | `604800` (7 дней) | Абсолютный срок сессии; от 1 ч до 90 дней, не меньше idle |
| `SETUP_MODE` | `web` | `web` — мастер `/setup` с bootstrap token; `cli_only` — web-инициализация отключена (`404`), первый администратор создаётся CLI |
| `BOOTSTRAP_DIR` | `/var/lib/plummy/bootstrap` | Каталог файла `setup-token` (`0700`, файл `0600`) |
| `BOOTSTRAP_TOKEN_TTL` | `86400` (24 ч) | Срок действия bootstrap token; от 10 мин до 30 дней |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` (uvicorn) | Адреса прокси, которым доверяется `X-Forwarded-For` (IP клиента для rate limit и audit) |
| `SECRETS_KEYRING_FILE` | — (обязателен в `production` для `api`/`worker`; dev compose: `/var/lib/plummy/secrets/keyring.json`) | Key ring шифрования секретов ([ADR-016](adr/0016-secret-encryption.md), §4); без него сохранение API keys отвечает `503 secrets_not_configured` |
| `CONFIG_FILE` | — (пустой allowlist) | TOML-файл Instance Settings со структурой, сейчас `[[network.allowlist]]` ([ADR-007](adr/0007-network-access-and-local-llm.md), §7.3); ≤ 256 КБ, невалидный файл → отказ старта |
| `WORKER_CONCURRENCY` | `2` (dev compose) | Число процессов Celery worker (флаг `--concurrency` в команде сервиса, не настройка приложения) |
| `INGESTION_MEMORY_LIMIT` | `4g` (dev compose) | `mem_limit` контейнера `worker-ingestion` (Compose, не настройка приложения). OCR скан-PDF ([ADR-035](adr/0035-ocr-for-scanned-pdfs.md)) занимает до ≈2 ГБ; меньше `3g` не ставить |
| `STORAGE_BACKEND` | `local` | `local` (каталог `STORAGE_PATH`) или `s3` ([ADR-022](adr/0022-s3-compatible-storage.md)) |
| `S3_ENDPOINT_URL`, `S3_BUCKET` | — (обязательны при `s3`) | `http(s)://host[:port]` без пути; бакет создаёт администратор. Plain `http` и внутренние адреса — только с записью allowlist `purposes = ["storage"]` (проверяется при старте; CIDR — адрес S3-сервера `/32`, чтобы не включить PostgreSQL и Redis) |
| `S3_ACCESS_KEY_ID` / `_FILE`, `S3_SECRET_ACCESS_KEY` / `_FILE` | — (обязательны при `s3`) | Ключи учётной записи с доступом только к бакету; секрет — файлом |
| `S3_REGION`, `S3_PREFIX` | `us-east-1`, пусто | Регион подписи SigV4; префикс ключей (`a-z0-9-` сегменты, каждый с `/`), чтобы делить бакет |
| `STORAGE_PATH` | `/var/lib/plummy/storage` | Корень storage (области `quarantine` и `documents`); заменяет черновые `PLUMMY_STORAGE_PATH`, `PLUMMY_QUARANTINE_PATH` |
| `QUARANTINE_TTL` | `86400` (24 ч) | Срок хранения файлов в quarantine до cleanup; от 10 мин до 7 дней |
| `UPLOAD_MAX_BYTES` | `52428800` (50 МБ) | Наибольший принимаемый upload (проверяется при потоковой записи); от 1 КБ до 2 ГБ; заменяет черновое `PLUMMY_UPLOAD_MAX_BYTES` |
| `RATE_LIMIT_GENERAL_PER_MINUTE` | `300` | Общий лимит запросов к API в минуту: на пользователя, без сессии — на IP; health и SSE-поток чата не считаются; от 10 до 100 000 (шаг 12.5, SECURITY_MODEL §13) |
| `CHAT_GENERATION_TIMEOUT_SECONDS` | `120` | Жёсткий предел одного ответа чата вместе с retrieval ([ADR-019](adr/0019-answer-generation-in-api-process.md)); от 10 до 600 с. Прокси перед API должен держать SSE-соединение не меньше этого |
| `CHAT_MAX_CONCURRENT_GENERATIONS` | `32` | Одновременные ответы чата всей инсталляции, все процессы API вместе (аудит SEC-03); от 1 до 10 000. Сверх — `429 rate_limited`; на пользователя — по-прежнему 2 ([ADR-019](adr/0019-answer-generation-in-api-process.md)) |

`NAME` и `NAME_FILE` одновременно — ошибка конфигурации. Невалидная конфигурация → сообщение без значений секретов
и exit code 1. Frontend: `VITE_API_BASE_URL` (по умолчанию `/api/v1`) — публичное значение, попадает в bundle.
`VITE_SHOW_AUTHOR_LINK` (по умолчанию `true`; в production — `PLUMMY_SHOW_AUTHOR_LINK`, build arg образа `nginx`)
со значением `false` скрывает ссылку на сайт автора под полем ввода чата; ссылка на репозиторий GitHub рядом с
версией остаётся всегда. Значение встраивается при сборке: после изменения — `up -d --build nginx`.

**Первый запуск в разработке.** После `docker compose up --build` шаг `migrate` выпускает setup token. Получить
ссылку на мастер установки и открыть её (токен — во фрагменте ссылки, §6):

```bash
docker compose run --rm migrate python -m plummy.cli setup link
```

Мастер требует работающую почту (тестовое письмо и код подтверждения). Без почтового сервера первого администратора
создаёт CLI: `docker compose run --rm -it migrate python -m plummy.cli admin create --email … --display-name …`.

Повторные `up` действующий токен не меняют; после настройки `init-token` ничего не выпускает и удаляет файл.
Полный сброс локальной инсталляции — `docker compose down -v` (удаляет все данные разработки).

**Зависимости frontend в dev.** Контейнер `frontend` монтирует `src/`, а `node_modules` берёт из образа. При
старте он сравнивает смонтированный `apps/frontend/package-lock.json` с тем, из которого собран образ; если они
различаются, контейнер останавливается с подсказкой `docker compose up --build frontend` (без проверки Vite падал бы
на импорте нового пакета).

**E2E-стек (Playwright, Фаза 8).** `compose.e2e.yaml` накладывается на `compose.yaml` в отдельном проекте
`plummy-e2e`: порты не публикуются (стек работает рядом с dev-стеком), фейковый OpenAI-compatible провайдер
`fake-llm` (`deploy/e2e/fake_llm.py`, только stdlib) живёт во внутренней сети `llm` с фиксированной подсетью, и
backend/worker достигают его только через запись allowlist в тестовом `CONFIG_FILE` (`deploy/e2e/plummy.toml`,
[ADR-007](adr/0007-network-access-and-local-llm.md)). `worker-ingestion` собирается из образа `dev` (тесты
загружают Markdown; Docling проверяет job CI «Ingestion»). Раннер `e2e` (образ Playwright) работает в сетевом
пространстве `frontend`, поэтому браузер открывает доверенный origin `http://localhost:5173`; том bootstrap
смонтирован ему только для чтения — global setup создаёт первого администратора на свежем стеке. С Фазы 9 в той же
сети работает `fake-google` (`deploy/e2e/fake_google.py`, только stdlib): OAuth с проверкой client secret,
redirect URI и PKCE и Drive v3 с фиксированным деревом; backend и worker получают тестовый OAuth client
(`GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET` — значения фейка) и адреса Google из секции
`[connectors.google_drive]` тестового `CONFIG_FILE`, браузер открывает страницу согласия фейка по имени сервиса. С
Фазы 10 рядом работает `fake-microsoft` (`deploy/e2e/fake_microsoft.py`, только stdlib): Entra ID одного tenant
(PKCE, client secret, ротация refresh token) и Microsoft Graph с сайтом, библиотекой и delta; backend и worker
получают `MICROSOFT_OAUTH_*` фейка и адреса из секции `[connectors.microsoft_365]`. Рядом работает `fake-yandex`
(`deploy/e2e/fake_yandex.py`, только stdlib, [ADR-040](adr/0040-yandex-disk-connector.md)): Yandex ID с PKCE, `device_id`,
страницей кода (`/verification_code`, его вставляет тест) и отзывом устройства и Disk REST API с фиксированной папкой; клиента фейка тест вводит на `/admin/connectors`, адреса —
из секции `[connectors.yandex_disk]`. С Фазы 14 там же работает
`fake-oidc` (`deploy/e2e/fake_oidc.py`, только stdlib): OpenID Connect provider входа с discovery, JWKS и ID token
`RS256` (ключ генерируется при старте), PKCE и client secret; backend получает `OIDC_*` фейка (`link_only`), запись
allowlist с назначением `identity`, а тест выбирает на странице фейка email, его подтверждение или отказ. С Фазы 15
работает `fake-smtp` (`deploy/e2e/fake_smtp.py`, на образе backend ради `cryptography`): почтовый relay со
`STARTTLS` и `AUTH PLAIN`; свой CA он пишет в общий volume, откуда его читает worker (`SMTP_CA_FILE`), запись
allowlist — `smtp://fake-smtp:2525` с назначением `mail`; доставленные письма тест сброса пароля читает через
HTTP-порт фейка. `fake-hub` (`deploy/e2e/fake_hub.py`, только stdlib) отдаёт вместо Hugging Face крошечную
ONNX-модель `deploy/e2e/bge-m3` (1024 измерения, несколько килобайт), а `embedding-service` работает с ней по-настоящему;
модель подменяет `EMBEDDING_MODEL_SPEC_FILE`, запрещённый при `APP_ENV=production`. Всё это —
тестовая инфраструктура, в production не используется.

```bash
export COMPOSE_PROJECT_NAME=plummy-e2e COMPOSE_FILE=compose.yaml:compose.e2e.yaml COMPOSE_PROFILES=e2e
docker compose up --build --detach --wait backend worker worker-mail worker-ingestion scheduler frontend fake-llm fake-google fake-microsoft fake-yandex fake-oidc fake-smtp fake-hub embedding-service
docker compose run --rm -T e2e
docker compose down --volumes
```

## 1. Модель развёртывания (реализовано, шаг 11.2)

- Docker + Docker Compose + Nginx ([ADR-023](adr/0023-production-deployment.md)). Два самостоятельных файла:
  `compose.yaml` — разработка (§0), `compose.prod.yaml` — production (не overlay: в dev-файле bind mounts кода, порты и
  значения по умолчанию, недопустимые в production). Один хост для MVP; `backend` и `worker` масштабируются
  независимо (§9).
- Наружу публикуется **только** Nginx (`80` → редирект, `443`). PostgreSQL, Redis, S3, API и worker портов не
  публикуют. Образы — prod-таргеты Dockerfile, код не монтируется, корневые ФС сервисов приложения `read_only`
  (`tmpfs` для `/tmp`), `no-new-privileges`, `cap_drop: ALL`, лимиты `cpus`/`mem_limit`/`pids_limit`.

### 1.1 Установка

```bash
sudo sh deploy/prod/init-secrets.sh                  # секреты и key ring в deploy/prod/secrets/ (значения не печатаются)
cp deploy/prod/prod.env.example deploy/prod/.env     # PUBLIC_URL, имя сервера, storage, лимиты
# сертификат: deploy/prod/certs/fullchain.pem и privkey.pem (или PLUMMY_TLS_CERT / PLUMMY_TLS_KEY в .env)
docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 up -d --build --wait
docker compose -f compose.prod.yaml --env-file deploy/prod/.env run --rm migrate \
  cat /var/lib/plummy/bootstrap/setup-token          # токен первоначальной настройки (§6)
```

Затем открыть `PUBLIC_URL`, создать первого администратора по токену. **Сразу** скопировать
`deploy/prod/secrets/keyring.json` в отдельное защищённое место (§4). `--profile s3` включает встроенный S3-сервер
(versitygw) и одноразовый `s3-init` (учётная запись приложения с ролью `user` и бакет `S3_BUCKET`, идемпотентно); с
внешним S3 профиль не указывается, а в `.env` задаются `S3_ENDPOINT_URL` (`https`), `S3_BUCKET`, `S3_REGION`, ключи —
в `secrets/s3_access_key_id` и `secrets/s3_secret_access_key` до первого запуска. Свой `CONFIG_FILE` (локальная
модель, §7.3) — переменная `PLUMMY_CONFIG_FILE` (по умолчанию `deploy/prod/plummy.toml`, в нём запись allowlist
встроенного S3).

Сертификат и ключ монтируются как Docker secrets; Nginx читает их как uid `101`, поэтому ключ — `0400` с владельцем
`101` (или `0444` в каталоге `0700`). Получение и продление сертификата (ACME) — вне стека: после продления
`docker compose … restart nginx`.

## 2. Сервисы (`compose.prod.yaml`)

| Сервис | Назначение | Сети | Секреты | Volumes |
|---|---|---|---|---|
| `nginx` | TLS, SPA, reverse proxy на API, SSE без буферизации (таргет `web` образа frontend) | `public`, `app` (`172.30.200.10`) | TLS cert/key | — |
| `backend` | FastAPI (`PROCESS_ROLE=api`) | `app`, `data`, `egress`, `embeddings` | БД (runtime-роль), Redis, `SECRET_KEY`, key ring, S3 | `storage-data`*, анонимный `/var/tmp` |
| `worker` | Embeddings, sync, maintenance, файлы локальной модели (`default`, `embeddings`, `maintenance`, `connectors`, `models`) | `data`, `egress`, `embeddings` | как у `backend` | как у `backend`, `embedding-models` |
| `worker-mail` | Исходящая почта (только очередь `mail`, ADR-028 §4) | `data`, `egress` | как у `backend` (S3 — только для проверки общей конфигурации) | анонимный `/var/tmp` |
| `worker-ingestion` | Parsing (очередь `ingestion`, образ `ingestion` с Docling), без интернета | `data` | БД (runtime-роль), Redis, S3 | как у `backend` |
| `scheduler` | Celery beat, ровно один | `data` | БД (runtime-роль), Redis | — |
| `migrate` | Одноразовый шаг: `alembic upgrade head` + `db grant-runtime` + `setup init-token`; retention аудита по таймеру хоста (§6.1) | `data` | БД (владелец схемы, `migration_database_url`), Redis | `bootstrap-data` |
| `postgres` | PostgreSQL + pgvector (образ — `deploy/postgres/Dockerfile`: `pgvector/pgvector:0.8.7-pg17` с обновлениями безопасности Debian); роли по ADR-011 и ADR-024 (`deploy/prod/postgres-initdb`) | `data` | пароли `postgres`, владельца и runtime-роли | `postgres-data` |
| `redis` | Брокер, rate limits, locks; `requirepass` из секрета (образ — `deploy/redis/Dockerfile`: `redis:8.12-alpine` с обновлениями безопасности Alpine) | `data` | `redis_conf` | `redis-data` |
| `s3`, `s3-init` | Встроенный S3-сервер (profile `s3`): versitygw (образ — `deploy/versitygw/Dockerfile`: `versity/versitygw:v1.11.0` с обновлениями безопасности Alpine), admin API только на loopback | `data` (`172.30.201.10`) | ключи root и приложения | `s3-data`, `s3-iam` |
| `embedding-service` | Локальная модель BGE-M3 (profile `local-embeddings`, таргет `embeddings`, ADR-043): ONNX Runtime за внутренним HTTP API, без интернета | `embeddings` (`172.30.202.10`) | — | `embedding-models` (только чтение) |

\* только при `STORAGE_BACKEND=local` (один хост). `PROCESS_ROLE` (`api`, `worker`, `ingestion`, `scheduler`,
`migrate`) определяет, какие секреты процессу обязательны в production: `SECRET_KEY`, `PUBLIC_URL` и
`SECRETS_KEYRING_FILE` — только `api` и `worker`; `APP_DEBUG=false`, `SESSION_COOKIE_SECURE=true` и `https` в
`PUBLIC_URL` — для всех. Загрузки и входные файлы парсера спулятся в `TMPDIR=/var/tmp` — анонимный volume контейнера
(место на диске не меньше `UPLOAD_MAX_BYTES` на одновременную операцию), а не в `tmpfs`.

## 3. Конфигурация окружения (Instance Settings, ADR-006)

Источники по приоритету: переменные окружения → `*_FILE` (Docker secrets) → конфигурационный файл
`CONFIG_FILE` (TOML) для структурированных значений. Невалидная конфигурация → отказ старта с понятной
ошибкой. `.env.example` содержит все переменные без секретных значений.

| Группа | Переменные | Секрет |
|---|---|---|
| Общие | `PUBLIC_URL`, `APP_ENV`, `LOG_LEVEL` (реализовано, §0) | — |
| БД | `DATABASE_URL_FILE` (у сервисов — runtime-роль, у `migrate` — владелец схемы), `DB_POOL_SIZE`; `DATABASE_RUNTIME_ROLE` (только `migrate`, `db grant-runtime`); `AUDIT_RETENTION_DAYS` (365, минимум 30; `maintenance prune-audit`) — [ADR-024](adr/0024-database-owner-and-runtime-roles.md); `USAGE_EVENTS_RETENTION_DAYS` (400) и `USAGE_ROLLUPS_RETENTION_DAYS` (1830), минимум 35, `maintenance prune-usage` — [ADR-031](adr/0031-ai-usage-and-cost-accounting.md) | да (URL) |
| Redis | `PLUMMY_REDIS_URL_FILE` | да |
| Шифрование | `SECRETS_KEYRING_FILE` (key ring с `key_id`, реализовано, §0; заменяет черновое `PLUMMY_SECRETS_KEY_FILE`) | **да, хранится вне БД и отдельно от backup** |
| Storage | `STORAGE_BACKEND`, `STORAGE_PATH`, `QUARANTINE_TTL` (реализовано, §0); `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_REGION`, `S3_PREFIX`, `S3_ACCESS_KEY_ID_FILE`, `S3_SECRET_ACCESS_KEY_FILE` — шаг 11.1, [ADR-022](adr/0022-s3-compatible-storage.md) | частично |
| Setup | `SETUP_MODE` (`web` \| `cli_only`), `BOOTSTRAP_DIR`, `BOOTSTRAP_TOKEN_TTL` (реализовано, §0) | — |
| Безопасность | `CORS_ORIGINS`, `SESSION_IDLE_TTL`, `SESSION_ABSOLUTE_TTL`, `SESSION_COOKIE_SECURE` (реализовано, §0); `RATE_LIMIT_GENERAL_PER_MINUTE` (шаг 12.5); остальные лимиты rate limit — константы (ADR-013 §4) | — |
| Лимиты | `UPLOAD_MAX_BYTES`, `CHAT_GENERATION_TIMEOUT_SECONDS` (реализовано, §0); лимиты страниц/распаковки/времени парсинга — пока константы `ParseLimits`; одновременные генерации: 2 на пользователя — константа ([ADR-019](adr/0019-answer-generation-in-api-process.md)), на инсталляцию — `CHAT_MAX_CONCURRENT_GENERATIONS` | — |
| Jobs | `WORKER_CONCURRENCY` (реализовано в dev compose, §0); retry/backoff — в определении каждой задачи | — |
| Почта ([ADR-027](adr/0027-password-reset-by-email.md)) | `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (`starttls` \| `tls`), `SMTP_USERNAME`, `SMTP_PASSWORD_FILE`, `SMTP_FROM`, `SMTP_CA_FILE` (§7.7) | да (пароль) |
| Коннекторы | `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` / `GOOGLE_OAUTH_CLIENT_SECRET_FILE` (Фаза 9, §7.4, [ADR-020](adr/0020-google-drive-connector.md)); `MICROSOFT_OAUTH_TENANT_ID`, `MICROSOFT_OAUTH_CLIENT_ID`, `MICROSOFT_OAUTH_CLIENT_SECRET` / `MICROSOFT_OAUTH_CLIENT_SECRET_FILE` (Фаза 10, §7.5, [ADR-021](adr/0021-microsoft-365-connector.md)) | да (secret) |
| Вход через IdP (Фаза 14) | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE`, `OIDC_DISPLAY_NAME`, `OIDC_SCOPES`, `OIDC_PROVISIONING` (`link_only` \| `auto`), `OIDC_ALLOWED_EMAIL_DOMAINS`, `PASSWORD_LOGIN_ENABLED` (§7.6, [ADR-026](adr/0026-oidc-single-sign-on.md)) | да (secret) |
| Сеть | `[[network.allowlist]]` в `CONFIG_FILE` (ADR-007, реализовано; заменяет черновое `PLUMMY_CONFIG_FILE`) | — |
| Обновления ([ADR-041](adr/0041-upgrade-of-existing-installations.md)) | `UPDATE_CHECK_ENABLED` (`false` по умолчанию: проверка релизов на GitHub раз в 6 часов, §9); `PLUMMY_IMAGE_TAG`, `PLUMMY_IMAGE_PREFIX` — образы стека (записывает `upgrade.sh`) | — |
| Локальная модель ([ADR-043](adr/0043-local-bge-m3-embeddings.md)) | `EMBEDDING_SERVICE_URL`, `EMBEDDING_SERVICE_CIDR` (задаёт `compose.prod.yaml`), `EMBEDDING_MODELS_PATH` (`/var/lib/plummy/models`), `MODEL_AUTO_UNLOAD_TIMEOUT`, `EMBEDDING_DEVICE`, лимиты — §7.3a | — |

Изменение Instance Settings → перезапуск `api` и worker-сервисов. Через web-интерфейс Instance Settings не меняются.

## 4. Секреты

- Все секреты — файлы (Docker secrets), а не значения в `.env` или переменных окружения: `docker inspect` их не
  показывает (проверяется в CI). `deploy/prod/init-secrets.sh` один раз генерирует случайные пароли PostgreSQL, Redis и
  S3-сервера, `SECRET_KEY`, key ring, `database_url` и `redis_url`; существующие файлы не перезаписывает. Для БД —
  две роли (ADR-024): `db_password` и `migration_database_url` — владелец схемы, только для `migrate`;
  `db_runtime_password` и `database_url` — runtime-роль всех остальных сервисов. Прежний `database_url` с ролью
  владельца (до 0.5.0) скрипт переносит в `migration_database_url`. Под `root`
  каждому файлу назначается uid читающего сервиса (`10001` — приложение, `999` — PostgreSQL и Redis, `0` — S3-сервер) и
  режим `0400`; без `root` (рабочая станция) — `0444` в каталоге `0700`, и API предупреждает о доступном key ring.
  Каталог `deploy/prod/secrets/` — в `.gitignore`.
- OAuth client secrets коннекторов: файл в `deploy/prod/secrets/` и override-файл с секретом и переменной
  `GOOGLE_OAUTH_CLIENT_SECRET_FILE` / `MICROSOFT_OAUTH_CLIENT_SECRET_FILE` для `backend` и `worker` (client ID — в
  `.env`).
- **Key ring секретов** ([ADR-016](adr/0016-secret-encryption.md)) — JSON-файл `SECRETS_KEYRING_FILE`:
  `{"primary": "<key id>", "keys": {"<key id>": "<base64url, 32 байта>"}}`. В production создаётся при установке и
  монтируется файлом с правами `0400`; в dev compose его создаёт `migrate` (`secrets init-keyring`, существующий файл
  не перезаписывается). Потеря key ring делает недоступными все сохранённые API keys (их придётся ввести заново);
  резервная копия хранится **отдельно** от backup БД.
- Команды CLI (на сервере; в dev — `docker compose run --rm migrate python -m plummy.cli …`):
  `secrets generate-key` (печатает новую запись key ring — единственная команда, выводящая ключ), `secrets status`
  (число записей по `key_id`), `secrets rotate` (перешифровать записи на старых ключах), `secrets init-keyring`.
- Ротация ключа: добавить новый ключ в key ring и сделать его `primary` → перезапустить `api` и worker →
  `secrets rotate` → когда `secrets status` показывает 0 записей на старых ключах, удалить старый ключ из файла.
  Readiness сообщает `secrets: fail`, если ключ удалили раньше.
- Секреты никогда не пишутся в логи; `GET /api/v1/system/settings` показывает только `configured`, `primary_key_id` и
  число ключей.

## 5. Persistent volumes

| Volume | Содержимое | Backup | Примечание |
|---|---|---|---|
| `postgres-data` | БД, векторы, audit | **Да** (`pg_dump`, §10) | Основной источник истины |
| `s3-data` | Бакеты встроенного S3-сервера (оригиналы, extracted text, quarantine) | **Да** (через `objects.tar`, §10) | Не копировать файлы volume: метаданные в xattrs |
| `s3-iam` | Учётные записи встроенного S3-сервера | Нет | Пересоздаётся `s3-init` из секретов |
| `storage-data` | Документы при `STORAGE_BACKEND=local` | **Да** (через `objects.tar`, §10) | Только один хост |
| `embedding-models` | Файлы локальной модели BGE-M3, если администратор её скачал (2,28 ГБ) | Нет | Скачивается заново; после restore на новом хосте статус сам станет «Не установлена» |
| `redis-data` | Очереди и кэш | Нет | Состояние jobs восстанавливается из БД |
| `bootstrap-data` | Файл bootstrap token (`0600`, каталог `0700`) | Нет | Монтируется только в `migrate`, не в `backend`; после настройки файл удаляет следующий запуск `init-token` |
| `deploy/prod/secrets/` | Секреты и key ring (каталог хоста) | **Key ring — отдельно** от backup данных | §4 |

## 6. Bootstrap (ADR-006, реализовано)

1. Подготовить окружение и секреты (`.env.example`); в production задать `PUBLIC_URL` (https) и `SECRET_KEY`.
2. Подготовить роль приложения, БД и расширения (§6.1); запустить `postgres` и `redis`.
3. Выполнить `migrate`: `alembic upgrade head` и `python -m plummy.cli setup init-token`. Токен (256 бит, срок
   `BOOTSTRAP_TOKEN_TTL`, по умолчанию 24 ч) записывается в `BOOTSTRAP_DIR/setup-token` (`0600`); в БД хранится
   только SHA-256, в вывод и логи попадает только путь к файлу.
4. Запустить `api` (и остальные сервисы); дождаться readiness.
5. На сервере выполнить `python -m plummy.cli setup link` (в контейнере `migrate` или `backend`) и открыть
   напечатанную ссылку `<PUBLIC_URL>/setup#token=…`. Токен во фрагменте не уходит на сервер в запросе страницы;
   мастер забирает его в память и убирает из адресной строки. Можно и вручную: открыть `PUBLIC_URL` и ввести
   содержимое `BOOTSTRAP_DIR/setup-token`.
6. Пройти мастер ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md)); каждый шаг требует токен, прогресс
   хранится в `instance_state`, после перезагрузки мастер продолжает с текущего шага. Сначала — **язык**
   (английский или русский, [ADR-029](adr/0029-interface-localization.md) §6): на нём идут мастер и письма мастера,
   и он становится языком администратора.
   1. **Организация** — название (подставляется в письма).
   2. **Почта** — провайдер (Gmail, Яндекс, Mail.ru, Beget, Outlook / Microsoft 365 или свой SMTP-сервер; пресет
      заполняет сервер, порт и шифрование, все поля можно изменить), адрес отправителя, учётная запись и пароль
      relay (пароль шифруется в vault, нужен key ring — §4). Дальше — только после успешного тестового письма. Если
      задан `SMTP_HOST`, настройки берутся из конфигурации сервера и в мастере только проверяются (§7.7).
   3. **Администратор** — email, имя, пароль 12–128 символов.
   4. **Подтверждение** — `worker-mail` отправляет на email администратора 6-значный код (15 минут, 5 попыток,
      новый код — не чаще раза в 60 с). Верный код в одной транзакции с блокировкой `instance_state` создаёт
      пользователя с ролью `admin`, отмечает инсталляцию настроенной, гасит токен и открывает сессию.

   Устаревший `POST /setup/initialize` (без почты и подтверждения, **deprecated**) остаётся для автоматизации и
   отвечает `409`, когда инсталляция уже настроена.
7. Файл токена удаляется следующим запуском `init-token` (каждый `migrate`); вручную — `rm` в volume.

**CLI на сервере** (`python -m plummy.cli`, запускается в контейнере `migrate`/`backend`; пароли — скрытым вводом или
`--password-stdin`, никогда аргументом):

| Команда | Назначение |
|---|---|
| `setup init-token` | Выпустить токен, если инсталляция не настроена; действующий токен, совпадающий с файлом, не меняется; потерянный файл или истёкший токен — перевыпуск |
| `setup init-token --rotate` | Принудительно выпустить новый токен (старый перестаёт действовать) — токен утёк или потерян |
| `setup link [--rotate]` | Как `init-token`, но печатает ссылку на мастер `<PUBLIC_URL>/setup#token=…` и срок токена (вывод — секрет, не сохранять в логах) |
| `setup status` | Настроена ли инсталляция, включён ли web-setup, есть ли файл токена |
| `admin create --email … --display-name … [--password-stdin]` | Создать администратора. На ненастроенной инсталляции это и есть первоначальная настройка (токен гасится) |
| `admin reset-password --email … [--password-stdin]` | Новый пароль; все сессии пользователя отзываются |

Пример (dev compose): `docker compose run --rm migrate python -m plummy.cli setup init-token --rotate`.

**Потерян токен до завершения настройки.** Публичного механизма нет: только доступ к серверу. Выполнить
`setup init-token --rotate` и прочитать новый файл, либо создать администратора `admin create` (в том числе при
`SETUP_MODE=cli_only`). Каждое действие пишется в audit (`setup.token_issued`, `setup.completed`,
`admin.created_via_cli`).

**Потерян доступ администратора после настройки.** `admin reset-password` или `admin create` на сервере (audit
`admin.password_reset_via_cli` / `admin.created_via_cli`). Web-setup повторно не открывается: состояние хранится
флагом `instance_state.initialized_at`, а не выводится из числа пользователей.

### 6.1 PostgreSQL: роли и расширения (ADR-011, ADR-024, реализовано)

Выполняется администратором БД **до** первого запуска `migrate`. Ни приложение, ни миграции не получают прав
суперпользователя. Ролей три ([ADR-024](adr/0024-database-owner-and-runtime-roles.md),
[ADR-033](adr/0033-ingestion-database-role-and-redis-user.md)):

- **владелец схемы** (`PLUMMY_DB_USER`, по умолчанию `plummy`) — владеет БД и таблицами; под ним работают только
  `migrate`, backup/restore и `maintenance prune-audit`;
- **runtime-роль** (`PLUMMY_DB_RUNTIME_USER`, по умолчанию `plummy_app`) — API и workers: чтение и запись данных, на
  `audit_logs` только `SELECT`/`INSERT`, без DDL, `TRUNCATE` и `TEMPORARY`. Права выдаёт `migrate` после каждого
  `alembic upgrade` (`python -m plummy.cli db grant-runtime`): команда сбрасывает их к списку ADR-024 §2, в том числе
  после restore и новых ревизий. В production API и workers отказываются стартовать, если их роль может изменить
  журнал аудита;
- **роль разбора документов** (`PLUMMY_DB_INGESTION_USER`, по умолчанию `plummy_ingest`) — только `worker-ingestion`:
  чтение `ingestion_jobs`, `documents`, `document_versions`, `data_sources`, `knowledge_bases`,
  `knowledge_base_sources` и обновление их столбцов состояния; ни учётных записей, ни прав доступа, ни чанков.
  Права выдаёт та же команда, если у `migrate` задан `DATABASE_INGESTION_ROLE`. В production `worker-ingestion` не
  стартует, если его роль может читать `users`.

`compose.prod.yaml` делает всё это сам (`deploy/prod/postgres-initdb`). Для внешнего или управляемого PostgreSQL:

1. Ролью администратора (суперпользователь или администратор управляемого PostgreSQL) создать роли и БД:

   ```sql
   CREATE ROLE plummy LOGIN PASSWORD '<из менеджера секретов>'
     NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
   CREATE ROLE plummy_app LOGIN PASSWORD '<из менеджера секретов>'
     NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
   CREATE ROLE plummy_ingest LOGIN PASSWORD '<из менеджера секретов>'
     NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
   CREATE DATABASE plummy OWNER plummy;
   REVOKE ALL ON DATABASE plummy FROM PUBLIC;
   GRANT CONNECT ON DATABASE plummy TO plummy_app;
   GRANT CONNECT ON DATABASE plummy TO plummy_ingest;
   ```

   `plummy_app` не должна входить в роль `plummy` (`GRANT plummy TO plummy_app` запрещён): `db grant-runtime` это
   проверяет и отказывает.
2. Подключившись к этой БД той же ролью администратора, установить расширения:

   ```bash
   psql "postgresql://<admin>@<host>:5432/plummy" -v ON_ERROR_STOP=1 -f deploy/postgres/extensions.sql
   ```

   В управляемых сервисах сначала разрешить расширения `vector` и `citext` в настройках провайдера.
3. `migrate`: `DATABASE_URL_FILE` с ролью `plummy`, `DATABASE_RUNTIME_ROLE=plummy_app` и
   `DATABASE_INGESTION_ROLE=plummy_ingest`. `worker-ingestion` — `DATABASE_URL_FILE` с ролью `plummy_ingest`,
   остальным сервисам — с ролью `plummy_app`. Учётные данные администратора в окружение приложения не передаются.
4. Запустить `migrate`. Если расширения не установлены, ревизия `0001` завершается ошибкой со списком недостающих
   расширений и ссылкой на `extensions.sql`; если нет runtime-роли — `db grant-runtime` завершается ошибкой со
   ссылкой на этот раздел. В обоих случаях сервисы не стартуют.

**Обновление инсталляции, созданной до 0.5.0** (одна роль приложения), — однократно: backup (§10) →
`sudo sh deploy/prod/init-secrets.sh` (создаёт `db_runtime_password`, переносит прежний `database_url` в
`migration_database_url` и создаёт новый `database_url`) → `sudo sh deploy/scripts/split-db-roles.sh` (создаёт
runtime-роль суперпользователем контейнера `postgres` через локальный сокет; повтор безопасен) → `docker compose …
up -d --build --wait`. Для внешнего PostgreSQL вместо скрипта выполнить `CREATE ROLE plummy_app …`, `REVOKE` и
`GRANT CONNECT` из п.1. С 1.0.0 обновление с версий до 0.5.0 — через 0.5.0 ([ADR-025](adr/0025-semver-and-contract-stability.md) §4).

**Обновление инсталляции, созданной до ADR-033** (роль разбора документов и пользователь Redis `ingestion`), —
однократно: backup (§10) → `sudo sh deploy/prod/init-secrets.sh` (создаёт `db_ingestion_password`,
`ingestion_database_url`, `redis_ingestion_password`, `ingestion_redis_url` и переписывает `redis_conf` с
пользователем `ingestion`) → `sudo sh deploy/scripts/split-db-roles.sh` (создаёт `plummy_ingest`) → `docker compose
… up -d --build --wait` (Redis перечитывает `redis_conf` при пересоздании контейнера). Для внешнего PostgreSQL —
`CREATE ROLE plummy_ingest …` и `GRANT CONNECT` из п.1; для внешнего Redis — строка ACL из
[ADR-033](adr/0033-ingestion-database-role-and-redis-user.md) §3 и свой `ingestion_redis_url`.

**Retention журнала аудита** (1 год, `AUDIT_RETENTION_DAYS`) — задача хоста, не `scheduler`: удалять записи
может только владелец схемы. Пример systemd timer (или строка cron с той же командой):

```ini
# /etc/systemd/system/plummy-audit-retention.service
[Service]
Type=oneshot
WorkingDirectory=/opt/plummy
ExecStart=/usr/bin/docker compose -f compose.prod.yaml --env-file deploy/prod/.env run --rm --no-deps migrate python -m plummy.cli maintenance prune-audit

# /etc/systemd/system/plummy-audit-retention.timer
[Timer]
OnCalendar=weekly
Persistent=true
[Install]
WantedBy=timers.target
```

`--dry-run` только считает записи. Каждый запуск оставляет событие `maintenance.audit_pruned` (число и граница).
Под runtime-ролью (например, в контейнере `backend`) команда отказывает с подсказкой.

**Retention учёта AI** ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md) §3) устроен так же: события вызовов
провайдеров старше `USAGE_EVENTS_RETENTION_DAYS` (400) и дневные суммы старше `USAGE_ROLLUPS_RETENTION_DAYS`
(1830, пять лет) удаляет `maintenance prune-usage [--dry-run]` в контейнере `migrate` — тем же таймером хоста,
второй командой `ExecStart`. Значения меньше 35 отклоняются. Запуск оставляет событие `maintenance.usage_pruned`.
Часовые и дневные суммы пересчитывает задача `scheduler` раз в 5 минут; часовые хранятся 8 дней.

Новые версии могут добавить расширение или потребовать `ALTER EXTENSION … UPDATE`. Это отражается в release notes
как шаг администратора перед `migrate`.

## 7. Сетевая конфигурация (ADR-007)

### 7.1 Сегментация (реализовано, `compose.prod.yaml`)

| Сеть | Участники | Исходящий интернет |
|---|---|---|
| `public` | `nginx` | — (опубликованные порты) |
| `app` | `nginx` (`172.30.200.10`), `backend` | Нет (`internal`, `172.30.200.0/24`) |
| `data` | `backend`, `worker`, `worker-mail`, `worker-ingestion`, `scheduler`, `migrate`, `postgres`, `redis`, `s3` (`172.30.201.10`) | Нет (`internal`, `172.30.201.0/24`) |
| `egress` | `backend`, `worker`, `worker-mail` | Да — облачные провайдеры, Google/Microsoft, почтовый relay (через `SafeHttpClient` и политику сети) |
| `embeddings` | `backend`, `worker`, `embedding-service` (`172.30.202.10`, профиль `local-embeddings`, §7.3a) | Нет (`internal`, `172.30.202.0/24`) |
| `llm` | `backend`, `worker`, сервис локальной модели (override, §7.3) | Нет (`internal`), фиксированная подсеть |

Фиксированные адреса берутся из нижней половины подсетей, динамические — из верхней (`ip_range`), поэтому адрес
Nginx, S3-сервера и `embedding-service` никогда не достаётся другому контейнеру. `backend` доверяет `X-Forwarded-For` только от адреса Nginx
(`FORWARDED_ALLOW_IPS`); Nginx перезаписывает заголовок адресом клиента. Встроенный S3 разрешён записью allowlist
`deploy/prod/plummy.toml` с `allowed_cidrs = ["172.30.201.10/32"]` и `purposes = ["storage"]`: более широкий CIDR
включил бы PostgreSQL и Redis, что backend отклоняет при старте.

### 7.2 Второй рубеж egress

Приложение проверяет каждое соединение само (`SafeHttpClient`), но инфраструктура должна дополнительно:

- запретить контейнерам доступ к `169.254.169.254` и другим metadata endpoints (например, правила в цепочке
  `DOCKER-USER` или egress-прокси); в облаке — IMDSv2 с hop limit 1;
- не давать `worker-ingestion` выхода в интернет;
- не публиковать порт локальной модели на хосте во внешнюю сеть.

**Рекомендуемый сетевой фильтр egress** (аудит SEC-06 / INFRA-01). Сеть `egress` — обычная bridge-сеть Docker, и
при исполнении кода в `backend`, `worker` или `worker-mail` (например, через уязвимость зависимости) приложение
уже ничего не проверяет. Фильтр на хосте оставляет этим контейнерам только то, что им нужно: HTTPS к провайдерам
и коннекторам и SMTP к relay. Пример для iptables (цепочка `DOCKER-USER`, которую Docker не перезаписывает),
выполнить на хосте после первого `docker compose … up`:

```bash
EGRESS=$(docker network inspect plummy_egress -f '{{(index .IPAM.Config 0).Subnet}}')  # проект compose: plummy
iptables -N PLUMMY-EGRESS 2>/dev/null || iptables -F PLUMMY-EGRESS
iptables -A PLUMMY-EGRESS -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
iptables -A PLUMMY-EGRESS -d 169.254.0.0/16 -j DROP          # облачные metadata и link-local
# Внутренние адреса — только если ни один провайдер, IdP или relay не находится во внутренней сети;
# иначе перед этими строками разрешить конкретные адреса: iptables -A PLUMMY-EGRESS -d 10.0.5.20/32 -j RETURN
iptables -A PLUMMY-EGRESS -d 10.0.0.0/8 -j DROP
iptables -A PLUMMY-EGRESS -d 172.16.0.0/12 -j DROP
iptables -A PLUMMY-EGRESS -d 192.168.0.0/16 -j DROP
iptables -A PLUMMY-EGRESS -p tcp --dport 443 -j RETURN       # провайдеры, Google, Microsoft, IdP
iptables -A PLUMMY-EGRESS -p tcp -m multiport --dports 465,587 -j RETURN   # SMTP relay (порт из SMTP_PORT)
iptables -A PLUMMY-EGRESS -j DROP
iptables -C DOCKER-USER -s "$EGRESS" -j PLUMMY-EGRESS 2>/dev/null || iptables -I DOCKER-USER -s "$EGRESS" -j PLUMMY-EGRESS
```

- Порт OpenAI-compatible сервера не 443 (например, внешний Ollama на 11434) — добавить его отдельной строкой
  `RETURN` перед последней `DROP`. Локальная модель в сети `llm` (§7.3) этим правилом не затрагивается: сеть `internal`.
- Имя сети — `<проект compose>_egress`; подсеть Docker выбирает при создании сети, поэтому её читают из
  `docker network inspect`, а после `docker compose down` и повторного `up` правило в `DOCKER-USER` обновляют.
- Правила не переживают перезагрузку хоста: сохранить их (`netfilter-persistent save`, nftables-конфигурация
  дистрибутива) или выполнять скрипт systemd-юнитом после `docker.service`.
- Строже — исходящий HTTP-прокси с allowlist доменов; приложение его пока не поддерживает (`SafeHttpClient`
  соединяется напрямую с проверенным адресом).
- Проверка: `docker compose exec worker python -c "import socket; socket.create_connection(('1.1.1.1', 80), 3)"`
  должна завершиться timeout, а проверка соединения провайдера на `/admin/providers` — проходить.

### 7.3 Локальная модель (Ollama или OpenAI-compatible)

1. Запустить сервис модели в сети `llm` с фиксированной подсетью (или на хосте) без публикации порта наружу.
2. Добавить запись в конфигурационный файл:

   ```toml
   [[network.allowlist]]
   name           = "local-ollama"
   url            = "http://ollama:11434"
   purposes       = ["llm", "embedding"]
   provider_types = ["ollama"]
   allowed_cidrs  = ["172.30.10.0/24"]   # подсеть сети llm
   ```

   Для модели на хосте (`http://host.docker.internal:11434`) на Linux нужно сопоставление host-gateway и CIDR шлюза
   Docker bridge.
3. Перезапустить `backend` и `worker` (пример override-файла с сетью `llm` — [docs/guides/local-models.md](guides/local-models.md)).
4. В приложении (Administrator) создать провайдера с тем же `base_url` и выполнить connection test.

Allowlist по умолчанию пуст; примеры выше не являются значениями по умолчанию.

### 7.3a Встроенная локальная модель BGE-M3 ([ADR-043](adr/0043-local-bge-m3-embeddings.md))

Необязательна: без профиля `local-embeddings` сервис не запускается, его образ не собирается и не скачивается.
Руководство — [guides/local-models.md](guides/local-models.md).

1. Добавить `--profile local-embeddings` к обычной команде запуска:

   ```bash
   docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 --profile local-embeddings up -d --build --wait
   ```

   Compose складывает несколько `--profile`, но любой `--profile` в командной строке полностью отменяет
   `COMPOSE_PROFILES` из файла окружения. Поэтому либо все профили в команде, либо все в `COMPOSE_PROFILES`
   (`COMPOSE_PROFILES=s3,local-embeddings`) и ни одного `--profile`.
2. Запуск сервиса ничего не скачивает и не загружает в память. Администратор нажимает «Скачать и установить» на
   `/admin/embedding-providers`: `worker` скачивает 2,28 ГБ с Hugging Face (`huggingface.co`, `*.hf.co`, HTTPS), проверяет
   SHA-256 и пробную загрузку.
3. Правка `CONFIG_FILE` не нужна: адрес сервиса разрешают `EMBEDDING_SERVICE_URL` и `EMBEDDING_SERVICE_CIDR` из
   `compose.prod.yaml` (один адрес, назначение `embedding`). При смене подсети `embeddings` override-файлом меняются
   все три значения: подсеть, `ipv4_address` и `EMBEDDING_SERVICE_CIDR`.

| Переменная (`deploy/prod/.env`) | По умолчанию | Назначение |
|---|---|---|
| `EMBEDDINGS_CPUS`, `EMBEDDINGS_MEMORY_LIMIT` | `2`, `4g` | Лимиты контейнера. Загруженная модель занимает около 1,6 ГБ, на больших пакетах до 3 ГБ |
| `EMBEDDING_THREADS` | CPU контейнера | Потоки одного вызова модели |
| `EMBEDDING_MAX_CONCURRENCY`, `EMBEDDING_QUEUE_SIZE` | `1`, `32` | Одновременные вызовы модели и длина очереди; переполнение — `503`, вызывающий повторяет |
| `EMBEDDING_DEVICE` | `auto` | `auto`, `cpu`, `cuda` (образа с CUDA пока нет, ADR-043 §9) |
| `MODEL_AUTO_UNLOAD_TIMEOUT` | не задана | Секунды бездействия до выгрузки из памяти, `0` — никогда. Заданная здесь главнее интерфейса, где по умолчанию 600 |

Без интернета на сервере модель не скачать: состояние станет «Ошибка установки», остальное работает. После установки
интернет не нужен. Модель удаляет только администратор в интерфейсе; `docker compose down` её сохраняет,
`docker compose down --volumes` удаляет вместе со всеми данными.

### 7.4 Google Drive ([ADR-020](adr/0020-google-drive-connector.md))

1. В Google Cloud Console создать проект, включить **Google Drive API** и настроить OAuth consent screen:
   - тип **Internal** (Google Workspace) — верификация Google не нужна;
   - тип **External** — scope `drive.readonly` относится к restricted: до верификации (включая оценку безопасности
     CASA) приложение работает только для тестовых пользователей, а refresh token тестового приложения истекает
     через 7 дней.
2. Создать OAuth client типа **Web application** с Authorized redirect URI ровно
   `<PUBLIC_URL>/api/v1/data-sources/oauth/callback` (в production — `https`).
3. Ввести Client ID и секрет в «Настройки → Внешние источники» (`/admin/connectors`, право
   `system.connectors.manage`, [ADR-034](adr/0034-connector-oauth-clients-in-database.md); секрет шифруется, нужен key
   ring) — либо передать `GOOGLE_OAUTH_CLIENT_ID` и `GOOGLE_OAUTH_CLIENT_SECRET_FILE` сервисам `backend` и `worker`
   (переменные главнее страницы), задать `PUBLIC_URL`, перезапустить их. `GET /api/v1/system/settings` покажет `connectors.google_drive.configured = true` и
   `redirect_uri`.
4. Подключать **отдельную служебную учётную запись Google**, которой расшарены только нужные папки: выбор папки в
   приложении не ограничивает токен — он читает весь Drive учётной записи.
5. Отзыв: «Disconnect» в приложении отзывает токен у Google; дополнительно доступ можно отозвать на
   <https://myaccount.google.com/permissions>.

Записи allowlist для Google не нужны: адреса публичные, а хосты API и загрузки зафиксированы в коде. Секция
`[connectors.google_drive]` в `CONFIG_FILE` (подмена адресов Google) допустима только вне production — для E2E с
фейковым сервером.

### 7.5 Microsoft 365 ([ADR-021](adr/0021-microsoft-365-connector.md)) — с шага 10.1

1. В Entra admin center зарегистрировать приложение (*Single tenant*), платформа **Web**, Redirect URI ровно
   `<PUBLIC_URL>/api/v1/data-sources/oauth/callback`; создать client secret.
2. API permissions → Microsoft Graph → **Delegated**: `Files.Read.All`, `Sites.Read.All`, `User.Read`,
   `offline_access`; выдать **Grant admin consent** (`Sites.Read.All` без согласия администратора не работает).
3. Ввести tenant (GUID или домен; `common`/`organizations`/`consumers` отклоняются), Client ID и секрет в
   «Настройки → Внешние источники» — либо передать `MICROSOFT_OAUTH_TENANT_ID`, `MICROSOFT_OAUTH_CLIENT_ID` и
   `MICROSOFT_OAUTH_CLIENT_SECRET_FILE` сервисам `backend` и `worker` (переменные главнее страницы), задать
   `PUBLIC_URL`, перезапустить их.
4. Подключать **отдельную служебную учётную запись**, у которой есть доступ только к нужным библиотекам: выбор папки
   не ограничивает токен — он читает всё, что видит учётная запись во всех сайтах и OneDrive tenant.
5. Отзыв: «Disconnect» удаляет токен в приложении, но Microsoft не позволяет отозвать отдельный токен. Отзовите
   согласие в <https://myapps.microsoft.com> (учётная запись) или удалите согласие корпоративного приложения в Entra
   (администратор).

Client secret Entra имеет срок действия: продлите его до истечения, иначе обновление токенов перестанет работать.

### 7.5a Яндекс Диск ([ADR-040](adr/0040-yandex-disk-connector.md))

1. На <https://oauth.yandex.ru> под учётной записью организации создать приложение типа **«Для доступа к API или
   отладки»**. Redirect URI такого приложения Яндекс задаёт сам — `https://oauth.yandex.ru/verification_code`, его
   нельзя изменить и вводить ничего не нужно: после согласия Яндекс показывает код подтверждения, который
   пользователь вставляет в карточку источника (ADR-040 §1a). Приложения «Для авторизации пользователей» прав Диска
   не получают.
2. В доступах к данным выбрать Яндекс Диск REST API: **«Чтение всего Диска»** (`cloud_api:disk.read`) и **«Доступ к
   информации о Диске»** (`cloud_api:disk.info`).
3. Ввести ClientID и Client secret в «Настройки → Внешние источники» (`/admin/connectors`, право
   `system.connectors.manage`, пароль администратора; нужен key ring). Переменных окружения для Яндекса нет.
4. Подключать **отдельную учётную запись Яндекса** только с нужными папками: выбор папки не ограничивает токен —
   он читает весь Диск учётной записи.
5. Отзыв: «Disconnect» отзывает токены подключения у Яндекса (у каждого подключения своё устройство). Все доступы
   приложения учётная запись может отозвать на <https://id.yandex.ru/security> («Устройства, сервисы и пароли»).

Ленты изменений у Диска нет: источник по умолчанию проверяет Диск раз в час и при изменении заново обходит папку
(скачиваются только изменённые файлы). Записи allowlist не нужны: адреса публичные и зафиксированы в коде (API,
`downloader.disk.yandex.ru`/`downloader.dst.yandex.ru`, хранилище `*.storage.yandex.net`). Секция
`[connectors.yandex_disk]` в `CONFIG_FILE` допустима только вне production — для E2E с фейковым сервером.

### 7.6 Вход через корпоративный IdP — OIDC ([ADR-026](adr/0026-oidc-single-sign-on.md))

1. Зарегистрировать в IdP confidential client (Authorization Code, PKCE) с Redirect URI ровно
   `<PUBLIC_URL>/api/v1/auth/oidc/callback` и scopes `openid email profile`. IdP должен выдавать `email` и
   `email_verified`; issuer — принадлежащий организации (у Entra ID — tenant, не `common`/`organizations`).
2. Передать `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` сервису `backend`; при необходимости
   `OIDC_DISPLAY_NAME`, `OIDC_PROVISIONING` и `OIDC_ALLOWED_EMAIL_DOMAINS` (обязателен при `auto`). В production
   несекретные значения — в `.env` (`compose.prod.yaml` передаёт их `backend`), секрет — файлом в
   `deploy/prod/secrets/` и override-файлом с `OIDC_CLIENT_SECRET_FILE`, как у коннекторов. Перезапустить
   `backend` и проверить: `python -m plummy.cli oidc check` (discovery через сетевую политику, Redirect URI для
   регистрации).
3. Внутренний IdP (Keycloak, Authentik в сети организации) — запись allowlist с `purposes = ["identity"]`,
   `provider_types = ["oidc"]` (необязательно) и CIDR адреса IdP; внешний IdP проходит обычные проверки сети.
4. В режиме `link_only` (по умолчанию) создать пользователей в Users до их первого входа; email в
   PlummyKnowledge должен совпадать с подтверждённым email в IdP.
5. Отключать вход по паролю (`PASSWORD_LOGIN_ENABLED=false`) — только после проверки входа администратора через
   IdP. Если IdP недоступен: вернуть `PASSWORD_LOGIN_ENABLED=true`, перезапустить `backend`, при необходимости
   `plummy.cli admin reset-password`.
6. Пользователя, заблокированного в IdP, отключите и в Users: блокировка в IdP не завершает уже выданные сессии.

Пошаговая настройка Keycloak, Google Workspace и Entra ID — [docs/guides/sso.md](guides/sso.md). Ограничение:
Entra ID не выдаёт claim `email_verified`, поэтому первый вход через Entra ID отклоняется (`oidc_email_unverified`).

### 7.7 Почта и сброс пароля ([ADR-027](adr/0027-password-reset-by-email.md))

Исходящая почта нужна для кода подтверждения мастера установки, приглашений, уведомлений о смене email и сброса
пароля. Без настроенной почты маршруты сброса отвечают `404`, а на странице входа нет ссылки «Forgot password?».

Почту настраивают одним из двух способов ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md) §1):

- **В интерфейсе** (по умолчанию): шаг «Почта» мастера установки, затем «Настройки → Почта» (`/admin/mail`,
  право `system.mail.manage`). Настройки хранятся в БД (`mail_settings`), пароль relay — в vault; изменение
  требует пароля администратора, а смена сервера или учётной записи — заново пароля relay. Кнопка «Отправить
  тестовое письмо» показывает ответ сервера. `PUBLIC_URL`, `SMTP_CA_FILE` и allowlist (п. 3) остаются в
  конфигурации сервера.
- **Конфигурацией сервера** (`SMTP_*`, шаги ниже): если задан `SMTP_HOST`, он главнее БД, а в интерфейсе настройки
  только показываются и проверяются (`409 mail_managed_by_server` на изменение).

1. Взять у почтовой службы организации relay с TLS: `starttls` (обычно порт 587) или `tls` (implicit TLS, обычно
   465). Нешифрованного режима нет: relay без `STARTTLS` отклоняется (`starttls_unavailable`), сертификат
   проверяется всегда; собственный CA — `SMTP_CA_FILE` (PEM, дополняет системные корневые сертификаты).
2. Задать `SMTP_HOST`, `SMTP_FROM` (`kb@example.com` или `PlummyKnowledge <kb@example.com>`), при необходимости
   `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME` с паролем. В production несекретные значения — в `.env`
   (`compose.prod.yaml` передаёт их `backend`, `worker` и `worker-mail`), пароль — файлом в `deploy/prod/secrets/` и override-файлом
   с `SMTP_PASSWORD_FILE`, как у OIDC. `PUBLIC_URL` обязателен: из него строится ссылка в письме.
3. Внутренний relay (адрес в сети организации) — запись allowlist в `CONFIG_FILE`:
   `url = "smtp://relay.corp.example:587"` (или `smtps://…:465`), `purposes = ["mail"]` и `allowed_cidrs` адреса
   relay. Публичный relay проходит обычные проверки сети; metadata, loopback и адреса сервисов платформы запрещены
   всегда (ADR-007).
4. Письма отправляет сервис `worker-mail` — только очередь `mail` ([ADR-028](adr/0028-setup-wizard-and-mail-settings.md)
   §4; в `compose.yaml` и `compose.prod.yaml` уже так). Собственный Compose-файл без этого сервиса оставит запросы
   без писем; `SMTP_*` и `SMTP_PASSWORD_FILE` передаются и ему.
5. Перезапустить `backend` и `worker-mail` и проверить: `python -m plummy.cli mail check` (соединение, TLS,
   аутентификация) и `mail check --send-to <адрес>` (тестовое письмо). Секреты и ответы сервера команда не печатает.

Поведение: ссылка `<PUBLIC_URL>/reset-password#token=…` действует 30 минут и один раз; повторный запрос для той же
учётной записи в течение 60 секунд письма не отправляет, на адрес — не больше 3 запросов в час. Сброс завершает все
сессии пользователя. Письма получают только активные пользователи с паролем; при `PASSWORD_LOGIN_ENABLED=false`
сброс недоступен (`403`). События — `auth.password.reset_requested` (отказы с причиной, ошибки доставки с кодом
SMTP) и `auth.password.reset` в журнале аудита.

### 7.8 Учёт расходов AI и billing API провайдеров ([ADR-031](adr/0031-ai-usage-and-cost-accounting.md))

Учёт токенов и оценка стоимости работают без настройки: события пишут `backend` и `worker`, суммы
пересобирает задача `scheduler` раз в 5 минут. Фактические суммы читает `worker` (очередь `connectors`) раз в
час у провайдеров, которым администратор добавил admin-ключ на странице провайдера:

| Провайдер | Адрес | Ключ |
|---|---|---|
| OpenAI | `https://api.openai.com/v1/organization/costs` | Admin key организации (`sk-admin-…`) |
| Anthropic | `https://api.anthropic.com/v1/organizations/analytics/cost` | Admin API key (`sk-ant-admin…`) или ключ со scope `read:analytics` |

- Это публичные адреса: запись allowlist не нужна. Второй рубеж egress (§7.2) должен пропускать к ним `worker`.
- Если выход в интернет идёт через внутренний прокси или шлюз, ему нужна запись allowlist с назначением
  `billing` (отдельно от `llm`: ключ billing даёт доступ к расходам всей организации у провайдера):

  ```toml
  [[network.allowlist]]
  name          = "billing-gateway"
  url           = "https://ai-gateway.corp.example"
  purposes      = ["billing"]
  allowed_cidrs = ["10.20.0.15/32"]
  ```

- Локальные модели и OpenAI-compatible billing не имеют (`billing_not_supported`); их стоимость — по прайс-листу
  (для локальных — 0).
- Лимиты расходов и уведомления не требуют настроек; письма о порогах уходят через ту же почту (§7.7), без почты —
  только уведомления в интерфейсе. Уведомления хранятся 90 дней и удаляются автоматически.
- Retention событий и дневных сумм — §6.1 (`maintenance prune-usage`).

## 8. TLS и Nginx (реализовано, шаг 11.2)

Nginx ограничивает число одновременных запросов с одного адреса клиента: `PLUMMY_CONN_PER_IP` (по умолчанию 100,
потоки HTTP/2 считаются каждый), сверх — `429` (аудит INFRA-03). Это первая линия против удержания API
соединениями; лимиты приложения на пользователя и IP остаются основными. Если много пользователей выходят через
один NAT, значение увеличивают.

Установка только для внутренней сети (за VPN): `PLUMMY_BIND_ADDRESS` — адрес внутреннего интерфейса хоста, а не
`0.0.0.0` по умолчанию (аудит INFRA-05); тогда порты 80/443 не слушаются на внешних интерфейсах.

Образ — таргет `web` в `apps/frontend/Dockerfile` (официальный `nginx` на Alpine от uid 101, порты `8080`/`8443` внутри контейнера, статика
из `dist`), конфигурация — `deploy/nginx/`:

- TLS 1.2/1.3, `ssl_session_tickets off`; порт 80 отвечает только `301` на HTTPS (и `/nginx-health` для healthcheck).
- Заголовки и CSP — `deploy/nginx/security-headers.conf` ([ADR-023](adr/0023-production-deployment.md) §5): HSTS
  `max-age=31536000`, CSP со `style-src 'self' 'unsafe-inline'` только для стилей emotion/Chakra UI, `nosniff`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy`, COOP, CORP, `X-Frame-Options: DENY`; `server_tokens off`.
  Заголовки без CSP — `security-headers-common.conf`, настройки прокси без заголовков — `proxy-api-common.conf`:
  их отдельно подключает `location` исходного PDF (`/api/v1/documents/…/versions/…/file`), CSP которого
  (`sandbox`) задаёт API ([ADR-032](adr/0032-original-pdf-viewing.md)).
- `/api/` — прокси на `backend` без буферизации тела запроса (upload идёт потоком, лимит проверяет API);
  `/api/v1/chat/stream` — без буферизации ответа, `proxy_read_timeout` = `PLUMMY_STREAM_READ_TIMEOUT` (больше
  `CHAT_GENERATION_TIMEOUT_SECONDS`).
- `client_max_body_size` = `PLUMMY_CLIENT_MAX_BODY_SIZE` (немного больше `UPLOAD_MAX_BYTES`).
- `/assets/` кэшируется на год (имена с хэшем), оболочка SPA — `Cache-Control: no-cache`, остальные пути — fallback на
  `index.html`. В access log нет query string (OAuth codes, курсоры, поисковые запросы).
- Проверка в CI (job «Production stack»): `deploy/prod/smoke/smoke.py` — редирект, заголовки и CSP, readiness, Swagger
  выключен, setup → провайдер → KB → upload в S3 → индексация → поиск → SSE-ответ с проверенной цитатой → logout,
  всё через Nginx; `deploy/prod/smoke/checks.sh` — порты публикует только Nginx, секретов нет в `docker inspect`,
  key ring не доступен другим, ФС read-only, сервисы без интернета только во внутренних сетях.

## 9. Health, обновления, масштабирование

- `GET /api/v1/health/live`, `GET /api/v1/health/ready` используются healthcheck Compose; readiness не проходит, пока
  не применены миграции.
- Обновление ([ADR-041](adr/0041-upgrade-of-existing-installations.md), руководство —
  [guides/upgrade.md](guides/upgrade.md)): одна команда на хосте, от root (файлы секретов принадлежат сервисам):

  ```bash
  sudo sh deploy/scripts/upgrade.sh X.Y.Z --backup-dir /srv/plummy-backups   # --check — только preflight и заметки
  ```

  Скрипт читает версию работающего backend и отказывает в downgrade, повторной установке той же версии,
  dev-версиях и пути из версии старше `MIN_UPGRADE_FROM` (0.5.0; CLI `upgrade check-path`); переход через major
  разрешён с предупреждением. Дальше: код тега `vX.Y.Z` (продолжает скрипт новой версии) → образы новой версии, пока
  старая обслуживает пользователей (`PLUMMY_IMAGE_SOURCE=registry` — подписанные образы из
  `ghcr.io/dodoseek/plummyknowledge` с проверкой cosign; `build` — сборка из тега) → `init-secrets.sh` (только новые
  секреты) → preflight в новых образах (путь обновления и конфигурация каждого сервиса) → заметки релизов между
  версиями (CLI `upgrade notes`) и подтверждение (`--yes`) → окно обслуживания: остановка Nginx, worker-сервисов и
  scheduler, `backup.sh` (вместе с прежним `.env`) → `split-db-roles.sh`, `migrate` → новый стек и проверка его
  версии. Ошибка или прерывание после начала окна откатывает код, `.env` и образы, а если миграции начались —
  заменяет volume `postgres-data` копией (`restore.sh --no-deletions`: после дампа данные никто не менял). Внешняя БД
  не удаляется: скрипт печатает шаги отката. Работающий `embedding-service` обновляется вместе со стеком: его профиль
  скрипт добавляет сам. `--no-rollback` оставляет неудачное обновление для разбора.
- `migrate` после миграций выполняет `upgrade record-version`: версия и время записываются в
  `instance_state.installed_version`/`installed_at` (миграция `0035`), смена версии — событие аудита
  `system.upgraded`.
- Ручное обновление (без скрипта): backup (§10) → `git checkout` новой версии → `docker compose up -d --build --wait`
  → проверка readiness, входа и поиска. Миграции вниз не поддерживаются: откат — restore из backup.
- Уведомление о новой версии (выключено по умолчанию): `UPDATE_CHECK_ENABLED=true` — задача
  `plummy.maintenance.check_updates` в `worker` (очередь `maintenance`, beat раз в 6 часов) запрашивает
  `https://api.github.com/repos/Dodoseek/PlummyKnowledge/releases` через `SafeHttpClient` с назначением `updates`
  (публичный адрес, запись allowlist не нужна) и хранит результат в Redis (`plummy:updates:status`, 7 дней).
  `GET /api/v1/system/updates` (`system.settings.read`) отдаёт его странице «Настройки».
- Образы релиза публикует `release.yml` (job `images`, только при push тега): `backend`, `worker-ingestion`, `web`,
  `embedding-service`, `postgres`, `redis`, `versitygw` с тегами `X.Y.Z` и `X.Y`, подпись cosign keyless и build provenance. Новые пакеты
  GHCR создаются приватными — после первого релиза их нужно один раз сделать публичными.
- Upgrade path проверяется в CI:
  - job «Production stack»: схему БД предыдущего релиза (`UPGRADE_FROM`, сейчас `v0.5.0`) создают его миграции;
    `split-db-roles.sh` (§6.1) на ней ничего не меняет; стек текущего коммита мигрирует её до head и проходит весь
    smoke-сценарий, проверки ролей (`checks.sh`) и restore drill; стек идёт с профилем `local-embeddings`, без модели;
  - job «Upgrade from the latest release»: последний тег `vX.Y.Z` ставится и наполняется данными (smoke `run`
    этого тега), затем `upgrade.sh --here` с `PLUMMY_UPGRADE_FAULT=after-migrate` должен упасть и откатиться
    (версия и данные прежние — `smoke.py verify-upgrade`), после чего настоящее обновление до текущего коммита
    проходит `verify-upgrade` и `checks.sh`, а повторный запуск отказывает.

### 9.1 Масштабирование (шаг 11.5)

Один хост с Compose — модель развёртывания MVP (ADR-023 §1); сервисы масштабируются независимо. Лимиты CPU и
памяти — переменные `*_CPUS` и `*_MEMORY_LIMIT` в `deploy/prod/.env` (`prod.env.example`), они обязательны для
worker-сервисов (§8 п.6).

| Сервис | Как масштабировать | Ограничения |
|---|---|---|
| `backend` (API, SSE) | `docker compose up -d --scale backend=N`, затем `docker compose restart nginx` | Nginx разрешает имя `backend` при старте, новые реплики видит после перезапуска. Лимит одновременных генераций на пользователя и stop-флаг — в Redis, общие для всех реплик (ADR-019). Одна реплика держит до `DB_POOL_SIZE + DB_MAX_OVERFLOW` соединений с БД (по умолчанию 5 + 5) |
| `worker` (embeddings, maintenance, sync) | `WORKER_CONCURRENCY` (процессов в контейнере) и/или `--scale worker=N` | Каждый процесс — свой пул соединений; квоты embedding-провайдера ограничивают пользу от параллелизма |
| `worker-ingestion` (Docling) | Только `--scale worker-ingestion=N`; concurrency внутри контейнера — 1 | Память: `INGESTION_MEMORY_LIMIT` (4 ГБ по умолчанию) **на реплику** |
| `embedding-service` (BGE-M3) | Вертикально: `EMBEDDINGS_CPUS`, `EMBEDDINGS_MEMORY_LIMIT` | Ровно один: фиксированный адрес и одна копия модели в памяти |
| `scheduler` (Celery beat) | **Ровно один** | Второй экземпляр продублирует периодические задачи |
| `migrate` | Однократный | — |
| `postgres`, `redis`, `s3` | Вертикально: `POSTGRES_CPUS`, `POSTGRES_MEMORY_LIMIT` и т. д.; у Redis вместе с `REDIS_MEMORY_LIMIT` (512m) поднимают `REDIS_MAXMEMORY` (384mb, ~75 %: при достижении Redis отвечает ошибкой записи вместо OOM kill, `noeviction` не вытесняет задачи Celery, аудит INFRA-02) | Сумма пулов всех процессов должна оставаться ниже `max_connections` PostgreSQL (100 по умолчанию): `реплики backend × 10 + процессы worker × 10 + реплики worker-ingestion × 10 + scheduler` |

Признаки нехватки: jobs долго в `queued` на `/admin/jobs` — мало worker (`ingestion` — `worker-ingestion`,
`embeddings` — `worker`); `429 rate_limited` в чате — лимит одновременных генераций пользователя (2) или rate limit, а не число реплик API; `OOMKilled` в
`docker inspect` — поднять `*_MEMORY_LIMIT`. Несколько хостов, внешний PostgreSQL/Redis и оркестратор — вне MVP:
внешние PostgreSQL и S3 подключаются override-файлом (§4, ADR-022).

## 10. Backup и restore (реализовано, шаг 11.3)

Решение — [ADR-023](adr/0023-production-deployment.md) §6. Скрипты работают из корня репозитория с
`compose.prod.yaml` и `deploy/prod/.env` (или с заданными `COMPOSE_FILE`/`COMPOSE_ENV_FILES`); стек должен быть
запущен.

**Backup** — `sh deploy/scripts/backup.sh /srv/plummy-backups` создаёт каталог `plummy-<время UTC>/` (режим `0700`):

| Файл | Содержимое |
|---|---|
| `database.dump` | `pg_dump --format=custom` базы приложения под ролью приложения |
| `objects.tar` | все объекты storage (`documents/`, `quarantine/`) через `StorageProvider`: одинаково для local, встроенного S3 и внешнего S3 |
| `manifest.json` | версия, ревизия Alembic, `dump_started_at`, SHA-256 обоих файлов |

- Сначала БД, потом объекты: объекты всех документов, живых на момент дампа, есть в копии.
- **Key ring (`deploy/prod/secrets/keyring.json`) и bootstrap token в backup не входят** — скрипт отказывается
  завершиться, если они попали в каталог. Key ring копируется отдельно, хранится отдельно от backup; без него
  сохранённые API-ключи и OAuth-токены не расшифровать (их придётся ввести заново).
- Шифрование и вынос копии — обязанность администратора, например:
  `tar -C /srv/plummy-backups -cf - plummy-<время> | age -r <recipient> > plummy-<время>.tar.age`. Частота backup —
  не реже раза в сутки: при потере исходной БД удаления после последнего backup вернутся (ниже).
- Объекты storage не копируются как файлы volume: встроенный S3-сервер хранит метаданные объекта (ETag, тип,
  контрольные суммы) в xattrs, которые обычный архив теряет; через порт storage метаданные пересоздаются при `put`.

**Удаления после backup.** Всё, что удалено после дампа (документы, KB, источники и их отключение, диалоги,
пользователи), после restore вернулось бы. Пока исходная инсталляция доступна, на ней:

```bash
docker compose -f compose.prod.yaml --env-file deploy/prod/.env exec -T backend \
  python -m plummy.cli maintenance export-deletions --since <dump_started_at из manifest.json> --output - > deletions.json
```

Файл содержит только идентификаторы, типы и время (формат `plummy-deletions/1`) и счётчик изменений, которые не
применяются автоматически (отключение пользователя, отзыв роли и доступа к KB, смена пароля, отзыв сессий и т. п.):
их администратор просматривает в audit исходной инсталляции и повторяет вручную.

**Restore** — на чистую инсталляцию (новый хост или `docker compose down --volumes`) с теми же секретами,
прежде всего key ring:

```bash
sh deploy/scripts/restore.sh /srv/plummy-backups/plummy-<время> --deletions deletions.json
```

Порядок: проверка SHA-256 → PostgreSQL и Redis → проверка, что БД пуста (иначе отказ) → `pg_restore` (без записей
расширений: их ставит initdb, ADR-011; права не восстанавливаются — их заново выдаёт `migrate`, ADR-024) → storage,
`migrate` (upgrade до текущей версии и `db grant-runtime`) и API → `maintenance
import-objects` (существующие объекты не перезаписываются, повтор безопасен) → `maintenance reapply-deletions` → все
остальные сервисы, включая Nginx. Удаления применяются **до** того, как Nginx откроет доступ пользователям; каждое —
теми же use cases, что у API, от имени системы с audit `maintenance.deletion_reapplied`; уже удалённое пропускается,
удаление последнего администратора отклоняется. Без файла удалений нужен явный `--no-deletions`.

После restore: вход, поиск и цитата в чате; при потере key ring — повторный ввод секретов провайдеров и
переподключение источников.

**Restore drill** — job CI «Production stack» при каждом push: `smoke.py run` (два документа) → `backup.sh` →
`smoke.py delete-document` → `export-deletions` → `down --volumes` → `restore.sh` → `smoke.py verify-restore`
(удалённый документ — 404 и не находится поиском, сохранённый находится и переиндексируется из восстановленного
объекта, ответ с проверенной цитатой). Вручную — перед каждым обновлением на копии.

**Backup retention.** Удалённые данные остаются в backup до истечения его срока хранения (SECURITY_MODEL §16.2):
срок хранения копий администратор выбирает с учётом этого.

## 11. Troubleshooting

| Симптом | Где смотреть |
|---|---|
| Readiness не проходит | Логи `api`: БД, Redis, storage, неприменённые миграции, ошибки конфигурации |
| `migrate`: `Required PostgreSQL extensions are not installed` | Расширения не установлены администратором → §6.1 |
| `setup_token_invalid` | Токен истёк или погашен → `python -m plummy.cli setup init-token --rotate` (§6) |
| Провайдер: `endpoint_not_allowed` / `egress_denied` | Запись allowlist: URL, `purposes`, `allowed_cidrs`; фактический IP сервиса |
| Ответ чата приходит одним куском | Буферизация SSE в Nginx |
| Документы зависли в `processing` | Страница `/admin/jobs`: статус, stage, attempts. `queued` долго — `docker compose ps` (worker, `worker-ingestion`, `scheduler` healthy?), лимиты ресурсов; `scheduler` периодически переотправляет `queued` jobs, которые брокер не принял (для sync — и зависшие `running`). Ненужный job — «Stop», затем «Retry» |
| Job `failed`: `provider_auth_failed`, `provider_model_not_found` | Ключ или модель embedding-провайдера: `/admin/providers` → Test; после исправления — «Retry» |
| Job `dead`: `attempts_exhausted` (`provider_timeout`, `provider_rate_limited`, `provider_unavailable`, `transient_error` до этого) | Доступность провайдера и квоты; allowlist (`egress_denied` в логах worker); «Retry» после восстановления |
| Job `failed`: `unsupported_media_type`, `archive_limits_exceeded`, `unsafe_content`, `no_text`, `extraction_invalid` | Файл отклонён и не хранится: повтор даст тот же результат; конвертировать файл или проверить лимиты (`UPLOAD_MAX_BYTES`, лимиты архивов) |
| Job `failed`: `embedding_dimensions_mismatch` | Размерность профиля не совпадает с моделью → новый профиль с верной размерностью и reindex KB |
| Локальная модель: «Сервис модели не запущен» | `embedding-service` не запущен: `--profile local-embeddings` (§7.3a); `docker compose ps -a embedding-service`, его логи |
| Локальная модель: `out_of_memory` | Поднять `EMBEDDINGS_MEMORY_LIMIT` или уменьшить batch size на `/admin/embedding-providers` |
| Job `cancelled`: `cancelled_by_admin` / `document_deleted`, `source_*`, `superseded_by_sync`, `resource_unavailable` | Остановлен администратором (можно «Retry») / документ или источник удалён, изменён или заменён новой версией — повтор не нужен |
| Sync `failed`: `connector_auth_revoked` | Доступ к Google/Microsoft отозван: источник в `error`, переподключить в «External sources» карточки KB |
| Restore: `refusing: the database is not empty` | Restore только на пустые volumes: `docker compose down --volumes` или новый хост (§10) |
| После restore провайдеры не работают (`secrets` в readiness) | Не тот key ring: восстановить `deploy/prod/secrets/keyring.json` исходной инсталляции или ввести секреты заново (§4, §10) |

# ADR-033: Ingestion Database Role and Redis User

- **Status:** Accepted
- **Date:** 2026-12-05 (принят владельцем 2026-12-05: «все уязвимости закрыть рекомендуемым способом»)
- **Amends:** [ADR-024](0024-database-owner-and-runtime-roles.md) §1–§5 (третья роль),
  [ADR-023](0023-production-deployment.md) §3 (секреты `worker-ingestion`)
- **Закрывает:** SEC-02 / ARCH-02 / INFRA-04 аудита ([docs/audit/SECURITY_AUDIT.md](../audit/SECURITY_AUDIT.md))

## Context

`worker-ingestion` (стадии 2–7 [ADR-008](0008-unified-document-ingestion.md)) разбирает недоверенные файлы
Docling/pdfium/openpyxl в дочернем процессе с rlimits, минимальным окружением и без сети. Потомок работает под тем
же UID, что и worker, а файлы `/run/secrets/database_url` и `/run/secrets/redis_url` этот UID читает (иначе worker не
стартовал бы). Аудит подтвердил динамически: потомок с `env={}` читает окружение родителя через
`/proc/<ppid>/environ`.

До этого решения `database_url` worker-ingestion — runtime-роль `plummy_app` с DML на все таблицы (включая
`knowledge_base_access`, `user_roles`, `sessions`, `document_chunks`), а `redis_url` — пользователь Redis `default`
со всеми ключами и командами. Уязвимость исполнения кода в парсере превращалась в выдачу себе доступа к любой KB,
подмену чанков мимо use cases и audit, чтение состояния OIDC/OAuth и `FLUSHALL`.

## Decision

### 1. Третья роль БД — ingestion

`PLUMMY_DB_INGESTION_USER` (по умолчанию `plummy_ingest`): `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
NOREPLICATION NOBYPASSRLS NOINHERIT`, не член ролей `plummy`/`plummy_app`. Под ней работает только
`worker-ingestion`. Права — ровно список `INGESTION_PRIVILEGES` (`infrastructure/db/roles.py`):

| Таблица | Права |
|---|---|
| `ingestion_jobs` | `SELECT`; `UPDATE` столбцов состояния (`status`, `stage`, `result`, `attempt`, `error_code`, `error_message`, `started_at`, `finished_at`, `updated_at`, `celery_task_id`) |
| `documents` | `SELECT`; `UPDATE (processing_status, mime_type, updated_at)` |
| `document_versions` | `SELECT`; `UPDATE` результата извлечения (`status`, `error_code`, `error_message`, `processed_at`, `updated_at`, `mime_type`, `extracted_storage_key`, `parser`, `page_count`) |
| `data_sources`, `knowledge_bases`, `knowledge_base_sources`, `alembic_version` | `SELECT` |

Нет `INSERT`, `DELETE`, `TRUNCATE`, последовательностей, функций и DDL; нет доступа к `users`, ролям, группам,
`knowledge_base_access`, сессиям, токенам, `secret_references`, `data_source_credentials`, `mail_settings`,
чанкам и embeddings, диалогам, ассистентам, провайдерам и `audit_logs`. Новая таблица не получает ничего:
изменение кода, которому нужно больше, падает в тестах, а не расширяет роль молча.

Права выдаёт `migrate` той же командой `db grant-runtime` после `alembic upgrade`, когда задан
`DATABASE_INGESTION_ROLE`: `grant_ingestion` сбрасывает всё и выдаёт список заново в одной транзакции (как
ADR-024 §2). Роль, совпадающая с runtime-ролью, или отсутствующая роль — ошибка, `migrate` и сервисы не стартуют.

### 2. Проверка при запуске

ADR-024 §4 дополняется: процесс с `PROCESS_ROLE=ingestion` проверяет, что его роль не может читать `users`
(`RoleStatus.ingestion_only`). В production — отказ стартовать (`python -m plummy.check_config` в команде
контейнера), вне production — предупреждение.

### 3. Пользователь Redis ACL `ingestion`

В `redis_conf` production-стека:

```text
user ingestion on >… resetkeys ~plummy:celery:* resetchannels &* nocommands +@all -@dangerous
```

Только ключи пространства Celery (`global_keyprefix` = `plummy:celery:`); без ключей лимитов запросов
(`plummy:rl:`), состояния входа OIDC и OAuth коннекторов, генераций чата; без `@dangerous` (`KEYS`, `FLUSHALL`,
`CONFIG`, `DEBUG`, `MODULE` и др.). Pub/sub-каналы открыты: их использует `celery inspect ping` (healthcheck), данных
в покое в них нет. Проверено: задача, передача следующей стадии в очередь `embeddings`, результат и `inspect ping`
работают под этим пользователем; `GET plummy:rl:*`, `SET plummy:oidc:state:*`, `KEYS`, `FLUSHALL`, `CONFIG` —
`NOPERM`.

### 4. Секреты

`deploy/prod/init-secrets.sh` создаёт `db_ingestion_password`, `ingestion_database_url`,
`redis_ingestion_password`, `ingestion_redis_url` и переписывает `redis_conf` без строки `user ingestion` из тех
же паролей. `worker-ingestion` получает только `ingestion_database_url`, `ingestion_redis_url` и ключи S3 —
`database_url`, `redis_url`, key ring и `SECRET_KEY` у него не монтируются (проверяет `deploy/prod/smoke/checks.sh`).

### 5. Существующие инсталляции

Однократно при обновлении: backup → `sudo sh deploy/prod/init-secrets.sh` → `sudo sh deploy/scripts/split-db-roles.sh`
(создаёт отсутствующие роли, повтор безопасен) → `docker compose … up -d`. Без этого Compose не найдёт новые
файлы секретов, а `migrate` — роль. Внешний PostgreSQL — SQL из [DEPLOYMENT.md §6.1](../DEPLOYMENT.md).

## Alternatives

- **Потомок под отдельным UID без доступа к `/run/secrets`.** Сильнее, но требует setuid-помощника или запуска
  контейнера от root со сменой UID — противоречит non-root и `cap_drop: ALL` (ADR-023 §3). Отложено; роли
  ограничивают ущерб и в этом случае не мешают.
- **Передать DSN worker'у через дескриптор и закрыть до `exec` потомка + `PR_SET_DUMPABLE=0`.** Не защищает
  от того же UID, читающего файл секрета; Docker secrets — bind mount, удалить или `chmod` нельзя.
- **Отдельная очередь-шлюз (worker-ingestion не пишет в БД вообще, только возвращает результат).** Чище, но
  переписывает pipeline ADR-008 и протокол jobs; несоразмерно для P2.
- **ACL только на ключи очереди `ingestion`.** Невозможно: kombu хранит неподтверждённые сообщения всех очередей
  в общих ключах `unacked`/`unacked_index`, а worker-ingestion публикует следующую стадию в `embeddings`.

## Consequences

- Эксплойт парсера больше не даёт: чтения учётных записей, сессий, токенов и чанков; выдачи доступа к KB и ролей;
  подмены чанков; доступа к ключам Redis вне Celery и административных команд.
- Остаточный риск: в пределах своих таблиц роль может читать метаданные документов всех KB (имена, пути внешних
  источников) и портить статусы jobs/версий (DoS индексации, виден в `/admin/jobs`). Через Celery-пространство
  Redis можно читать и публиковать сообщения задач (в них только ID объектов; шаблон письма — параметры
  приглашения). Это меньше прежнего и требует 0-day в парсере.
- Обновление требует однократного шага администратора (§5); CHANGELOG — раздел Upgrade.
- Dev-volume, созданный до ADR-033, получает роль `split-db-roles.sh` или пересоздаётся.

## Security considerations

Проверяется тестами `tests/integration/test_database_roles.py` (запрет чтения 19 таблиц, запрет записи вне
столбцов состояния, идемпотентность и сброс ручных прав, отказ при совпадении с runtime-ролью, проверка при
запуске) и тем, что весь извлекающий этап integration-тестов (`test_document_upload.py`, `test_source_sync.py`)
выполняется под этой ролью. Production: `deploy/prod/smoke/checks.sh` (секреты контейнера, роль соединений,
права роли, `NOPERM` Redis).

## Implementation notes

- `Settings.database_ingestion_role` (`DATABASE_INGESTION_ROLE`) — только у `migrate`.
- Dev: `compose.yaml` — `x-ingestion-database-url`, роль создаёт `deploy/postgres/initdb`; Redis в dev без ACL
  (как и без пароля).
- Тесты: `TEST_INGESTION_DATABASE_URL` у `backend` (dev) — `ingestion_url()`/`ingestion_settings()` в
  `tests/integration/conftest.py`.

## Related documents

[ADR-008](0008-unified-document-ingestion.md), [ADR-023](0023-production-deployment.md),
[ADR-024](0024-database-owner-and-runtime-roles.md), [DEPLOYMENT.md §6.1](../DEPLOYMENT.md),
[SECURITY_MODEL.md](../SECURITY_MODEL.md), [docs/audit/SECURITY_AUDIT.md](../audit/SECURITY_AUDIT.md).

# Architecture audit

## Фактическая архитектура

Модульный монолит (ADR-002) на одном образе Python с разными ролями процессов (`PROCESS_ROLE`, ADR-023):

| Процесс | Вход | Что делает | Очереди |
|---|---|---|---|
| backend | FastAPI `/api/v1`, SSE `/chat/stream` | Все use cases API, генерация ответа в процессе API (ADR-019) | — |
| worker | Celery | Индексация (chunking, embeddings, переключение версии), синхронизация коннекторов, обслуживание | default, embeddings, maintenance, connectors |
| worker-ingestion | Celery | Стадии 2–7: проверка и разбор файла в дочернем процессе | ingestion |
| worker-mail | Celery | Отправка писем (`plummy.mail.send`) | mail |
| scheduler | Celery beat | Периодические задачи (sweep чата, синхронизация, rollup usage) | — |
| migrate | CLI | Alembic, права runtime-роли, setup token | — |

Код: `domain` → `application` (use cases, ports) → `infrastructure` (SQLAlchemy, Redis, httpx-адаптеры
провайдеров без SDK, Docling, S3 на SigV4); входы — `api` и `workers`; сборка зависимостей — `composition.py`.

### Поток запроса RAG

```mermaid
sequenceDiagram
  participant B as Браузер
  participant A as API (SendMessage)
  participant R as Redis
  participant DB as PostgreSQL
  participant P as Провайдер
  B->>A: POST /chat/stream (сессия, CSRF)
  A->>DB: ассистент + доступ ко всем его KB (ADR-005)
  A->>R: лимит chat, слот генерации
  A->>DB: вопрос и пустой ответ (streaming)
  A->>P: embedding запроса (SafeHttpClient)
  A->>DB: vector + FTS, фильтры доступа и версий в SQL
  A->>A: RRF, dedup, бюджет, c1…cn
  A->>P: правила + история + <documents> + вопрос
  P-->>A: поток токенов
  A-->>B: SSE: token / citation (только выданные ID)
  A->>DB: ответ, цитаты, generation_run, usage event
```

### Поток документа

```mermaid
flowchart LR
  U[Upload / sync] --> Q[quarantine + ingestion_job]
  Q --> I[worker-ingestion: inspection, parse в child]
  I --> N[нормализованный документ]
  N --> W[worker: chunking → embeddings → chunk_set]
  W --> S[атомарно: current_version, active_chunk_set]
  S --> O[старая версия → outdated, retention 3]
```

## Соответствие принципам

| Принцип | Наблюдение |
|---|---|
| Разделение слоёв | Соблюдается: SQL только в `infrastructure/db`, авторизация в use cases, routers тонкие (проверено на documents, chat, retrieval) |
| Dependency inversion | Ports в `application/ports.py`, `application/ai/ports.py`, адаптеры за ними; провайдеры без SDK |
| Один pipeline | Upload и коннекторы идут через одни стадии (ADR-008) |
| Тестируемость | Use cases собираются с фейками; интеграционные тесты на реальных PostgreSQL/Redis/S3 |
| Глобальное состояние | `_BACKGROUND` в `chat/send.py` — намеренное множество задач сохранения при обрыве стрима; иных скрытых глобалов не найдено |

## Недостатки и предложения

### ARCH-01 — крупные модули инфраструктуры (P4)

`infrastructure/db/unit_of_work.py` — 2991 строка, `application/ports.py` — 1372, `composition.py` — 1334.
Это не ошибка, но затрудняет ревью и повышает риск конфликтов. **Предложение:** вынести репозитории по
областям (`db/documents.py`, `db/identity.py`, …) — как уже сделано для `retrieval.py`, `chat.py`, `usage.py`.
Механический рефакторинг, только по согласованию; проверка — тот же набор тестов зелёный.

### ARCH-02 — права процессов не следуют их задачам (P2) — см. SEC-02

**Статус:** исправлено для `worker-ingestion` ([ADR-033](../adr/0033-ingestion-database-role-and-redis-user.md)):
роль `plummy_ingest` и Redis-пользователь `ingestion`. Отдельная роль `worker-mail` не вводилась — он не разбирает
недоверенный ввод.

Модель ADR-024 делит «владелец схемы / runtime», но runtime-роль одна для API, workers и разбора файлов.
**Предложение:** ADR «роли БД по процессам»: `plummy_app` (API, worker), `plummy_ingestion` (только таблицы
ingestion), `plummy_mail` (outbox и шаблоны); Redis ACL по сервисам.

### ARCH-03 — генерация в процессе API (P4, осознанное решение ADR-019)

Долгие SSE-ответы занимают соединения и память API; масштабирование — числом реплик API. Ограничения: слоты в
Redis, таймаут, heartbeat. Пересмотр не предлагается без измерений нагрузки (см. PERFORMANCE_AUDIT.md).

### Проверено и снято: `SET LOCAL enable_indexscan = off`

`SqlChunkSearch.by_vector` выключает index scan для точного перебора при < 10 000 кандидатов. Опасение, что
настройка затронет keyword-ветку, не подтвердилось: `RetrieveChunks.search` открывает для каждой ветки свою единицу
работы (свою транзакцию), `SET LOCAL` живёт только в транзакции vector-запроса.

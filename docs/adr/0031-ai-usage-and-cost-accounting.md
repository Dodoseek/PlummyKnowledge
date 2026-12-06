# ADR-031: AI Usage and Cost Accounting

- **Status:** Accepted
- **Date:** 2026-12-05 (утверждено владельцем проекта: «Утверждаю»; решения по вопросам ТЗ §7 — ниже)
- **Amends:** [ADR-007](0007-network-access-and-local-llm.md) (назначение allowlist `billing`),
  [ADR-024](0024-database-owner-and-runtime-roles.md) (новая append-only таблица с колоночным `UPDATE`),
  [ADR-025](0025-semver-and-contract-stability.md) (новые маршруты — только добавления 1.x),
  [ADR-028](0028-setup-wizard-and-mail-settings.md) (новые шаблоны писем об уведомлениях лимитов)
- **ТЗ:** [docs/specs/ai-usage-and-costs.md](../specs/ai-usage-and-costs.md)

## Context

Администратор не знает, сколько токенов и денег расходует инсталляция. Сейчас (проверено на `9dff0a5`):

- `UsageReport(input_tokens, output_tokens)` (`application/ai/ports.py`) приходит только в событии `Finished` чата и
  пишется в `generation_runs.prompt_tokens/completion_tokens` (DATABASE_SCHEMA §6.4). При остановке или ошибке
  `Finished` не приходит — usage теряется, хотя провайдер мог его прислать (Anthropic отдаёт входные токены уже в
  `message_start`).
- `EmbeddingProvider.embed` возвращает только векторы: индексация документов (`application/ingestion/indexing.py`),
  эмбеддинг запроса в чате и поиске по KB (`application/retrieval/use_cases.py`), тест профиля
  (`application/providers/embedding_profiles.py`) и `eval run` не учитываются вовсе.
- Кэшированные и reasoning-токены, время вычисления локальной модели, `request-id` провайдера не читаются.
- OpenAI-compatible адаптер не просит usage в потоке (`stream_options` не отправляется ради совместимости).
- Тест соединения провайдера — `GET /models` (`/api/tags`): токенов не тратит.
- Других вызовов LLM (заголовки диалогов, переписывание запроса) в коде нет.

**Главное требование владельца — только реальные данные провайдера.** Токены — только из ответа провайдера,
без токенизатора на нашей стороне. Деньги — два различимых слоя: начисленные провайдером (billing API) и оценка
(реальные токены × прайс-лист). Локальные модели — токены и время вычисления из ответа локального сервера.

### Сверка с документацией провайдеров (2026-12-05)

| Что | Источник | Факт |
|---|---|---|
| OpenAI Costs | [API reference: usage](https://developers.openai.com/api/reference/resources/organization/subresources/audit_logs/subresources/usage) | `GET /v1/organization/costs`, `Authorization: Bearer <admin key>`; `start_time`/`end_time` — Unix-секунды (`end_time` исключающий); `bucket_width=1d`; `group_by` ⊂ {`project_id`, `line_item`, …}; фильтр `project_ids`; пагинация `has_more` + `next_page` → `page`. Результат: `amount.value` (**число в долларах**), `amount.currency` (строчными, `"usd"`), `line_item`, `project_id` |
| OpenAI Usage | там же | `GET /v1/organization/usage/completions`, `/usage/embeddings`; `input_tokens` **включает** кэшированные, отдельно `input_cached_tokens`, `output_tokens`, `num_model_requests`; `group_by` `model`, `project_id` |
| Anthropic Cost (новый) | [Usage and Cost Analytics API](https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api), [reference cost](https://platform.claude.com/docs/en/api/beta/organization/analytics/cost/list) | `GET /v1/organizations/analytics/cost`, **beta**: заголовок `anthropic-beta: analytics-usage-cost-2026-08-24` + `anthropic-version`; Admin API key (`sk-ant-admin…`) или ключ со scope `read:analytics`; `starting_at`/`ending_at` RFC 3339, окно ≤ 31 дня, не раньше 2026-01-01 и не старше 365 дней; `time_bucket_width=1d`; `group_by` `model`, `workspace_id`, `token_type`; фильтр `workspace_ids`; `limit` 1–1000 строк; `next_page` → `page`, HTTP 410 — курсор устарел, начать заново. `cost.amount` — **десятичная строка в центах** (`"41280.000000"` = $412.80), `currency` всегда `USD`; `data_refreshed_at` — граница полноты, обновление ~4 ч (до 24 ч), правки до ~7 дней после конца месяца |
| Anthropic Cost (legacy) | [usage-cost-api](https://platform.claude.com/docs/en/manage-claude/usage-cost-api) | `GET /v1/organizations/cost_report` помечен **Legacy**, недоступен Claude Enterprise; не используем |
| Anthropic usage в потоке | [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming) | `usage` в `message_delta` **кумулятивный**; может содержать `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`; `input_tokens` не включает кэш |
| Цены OpenAI | [developers.openai.com/api/docs/pricing](https://developers.openai.com/api/docs/pricing) | за 1 млн токенов, Standard: `gpt-5-nano` 0.05 / кэш 0.005 / выход 0.40; `gpt-5-mini` 0.25 / 0.025 / 2.00; `gpt-5` 1.25 / 0.125 / 10.00; `text-embedding-3-small` 0.02; `text-embedding-3-large` 0.13 |
| Цены Anthropic | [platform.claude.com/docs/en/about-claude/pricing](https://platform.claude.com/docs/en/about-claude/pricing) | за 1 млн токенов: Haiku 5.5 — вход 0.10, запись кэша 5 мин 0.125 (1 ч 0.20), чтение кэша 0.01, выход 0.50 для промптов до 100 000 токенов; **свыше 100 000** — 0.50 / 0.625 / 1.00 / 0.05 / 2.50 (длина промпта считается со всеми входными токенами, включая кэш). Sonnet 5.5 — 2 / 2.50 / 4 / 0.10 / 10. Opus 5.5 — 4 / 5 / 8 / 0.20 / 20 |

Страница цен называет модели отображаемыми именами («Claude Haiku 5.5»); соответствие id `claude-haiku-5-5`,
`claude-sonnet-5-5`, `claude-opus-5-5` из `chatPresets.ts` проверяется live contract-тестом при реализации.
Отдельные пункты OpenAI Costs API (полный список `group_by`, лимит `limit`) прочитаны из сводки длинной страницы и
перепроверяются на шаге 17.5 по записанным ответам.

## Решения владельца (2026-12-05, ТЗ §7)

1. Статистику всей инсталляции (`usage.read`) видит **только Administrator**; Auditor — нет.
2. Личная статистика «мой расход» на `/account` — **в этой фазе** (шаг 17.6).
3. Синхронизация фактических сумм из billing API по admin-ключу — **в этой фазе** (шаг 17.5); ключ необязателен.
4. Лимиты расходов — **в этой фазе** (шаг 17.8): при пороге уведомление **в самой системе и по почте**; у каждого
   лимита администратор выбирает, жёсткий он или нет. Жёсткий лимит блокирует последующие запросы, нежёсткий только
   уведомляет, и работа продолжается (§9).
5. Срок хранения владелец не менял: события 400 дней, дневные агрегаты 5 лет (значения по умолчанию, настраиваются).

## Decision

### 1. Usage в портах и адаптерах (без SDK, ADR-002)

`UsageReport` расширяется; все поля необязательные, `None` = провайдер не сообщил:

| Поле | OpenAI | Anthropic | Ollama | OpenAI-compatible |
|---|---|---|---|---|
| `input_tokens` — **все** входные токены, включая кэш | `prompt_tokens` | `input_tokens + cache_read_input_tokens + cache_creation_input_tokens` | `prompt_eval_count` | `prompt_tokens` |
| `cached_input_tokens` | `prompt_tokens_details.cached_tokens` | `cache_read_input_tokens` | — | если есть |
| `cache_write_tokens` | — | `cache_creation_input_tokens` | — | — |
| `output_tokens` (включая reasoning) | `completion_tokens` | `output_tokens` | `eval_count` | `completion_tokens` |
| `reasoning_tokens` (подмножество output, для справки) | `completion_tokens_details.reasoning_tokens` | — | — | если есть |
| `compute_ms` | — | — | `total_duration` / 10⁶ (нс → мс) | — |
| `provider_request_id` | заголовок `x-request-id` | заголовок `request-id` | — | `x-request-id`, если есть |

Нормализация `input_tokens` к «всем входным» делает итоги сравнимыми между провайдерами; формула стоимости (§4)
вычитает кэш обратно. У Ollama `prompt_eval_count` может отсутствовать или быть меньше длины промпта, когда промпт
взят из KV-кэша сервера: пишем то, что сервер вернул, без досчёта.

**Частичный usage.** `stream_chat` принимает необязательный `usage: UsageMeter` — изменяемый объект, который
адаптер обновляет по мере прихода данных (Anthropic: `message_start`, кумулятивные `message_delta`; OpenAI и
OpenAI-compatible: финальный чанк; Ollama: строка `done`). При остановке, таймауте или ошибке вызывающий код читает
то, что успело прийти. OpenAI присылает usage только в последнем чанке, поэтому остановленный ответ OpenAI будет
`tokens_unknown` — фактические деньги за него видны только в billing-данных.

**Embeddings.** `EmbeddingProvider.embed` возвращает `EmbeddingResult(vectors, usage)`; адаптер суммирует usage
своих внутренних под-батчей (OpenAI `usage.prompt_tokens`, Ollama `/api/embed` `prompt_eval_count` и
`total_duration`). Все четыре вызывающих места обновляются в том же коммите.

**OpenAI-compatible:** адаптер отправляет `stream_options: {"include_usage": true}`. Если сервер отвечает `400`
до первого байта потока, адаптер повторяет запрос один раз без `stream_options` и запоминает это для провайдера в
памяти процесса (повтор бесплатен: отклонённый запрос не тарифицируется). Сервер без usage → `tokens_unknown`.

### 2. Учитываемые операции и запись событий

`operation`: `chat_answer`, `query_embedding` (чат, поиск по KB), `document_embedding` (индексация, событие на
вызов `embed` — батч), `embedding_profile_test`, `evaluation` (`eval run`, CLI), `conversation_title` (название диалога после первого
ответа, добавлено [ADR-037](0037-generated-conversation-titles.md)). `connection_test` токенов не тратит
и событий не пишет; появится операция, если тест станет вызывать модель.

- Новый порт `UsageRecorder.record(event)` в `application/usage/`; реализация пишет в **своей** транзакции,
  отдельно от транзакции use case. Ошибка записи логируется (код ошибки и операция, без содержимого) и **не**
  прерывает ответ чата или задачу индексации.
- Чат: событие пишется в `_save` для всех исходов (`succeeded` | `failed` | `cancelled`, включая отключение
  клиента) — с тем usage, что успел прийти в `UsageMeter`. `generation_runs` получает `usage_event_id`.
- Индексация: событие после каждого успешного `embed`. Ключ идемпотентности
  `document_embedding:{job_id}:{attempt}:{первый chunk_id батча}` (`UNIQUE`, `ON CONFLICT DO NOTHING`): повтор
  записи не дублирует событие, а настоящий повторный вызов провайдера на новой попытке — отдельное событие, потому
  что провайдер за него тоже заплатил. Неуспешный вызов embeddings usage не возвращает — событие `failed` с
  `tokens_unknown`.
- `tokens_unknown = true`, если не пришло ни `input_tokens`, ни `output_tokens`.

### 3. Хранение (миграция `0024`; `0023` занята ADR-030)

- **`ai_usage_events`** — одно событие на вызов провайдера: `id`, `occurred_at`, `operation`, `status`,
  `provider_id` (FK `SET NULL`), `provider_type`, `model_id` (строка — история переживает удаление модели),
  `model_config_id`, `embedding_profile_id`, `user_id`, `assistant_id`, `conversation_id`, `knowledge_base_id`,
  `document_id`, `job_id` (все FK `SET NULL`), токены и `compute_ms` из §1, `tokens_unknown`, `error_code`
  (типизированный код провайдера для дашборда «Ошибки», `NULL` при успехе), `estimated_cost numeric(24,12) NULL`, `currency char(3)` (`USD`), `price_id` (FK `model_prices`, `NULL` = цены
  нет), `cost_calculated_at`, `provider_request_id`, `idempotency_key` (`UNIQUE NULL`). **Никакого текста**
  запросов, ответов, документов и prompts. Индексы: `(occurred_at)` BRIN, `(provider_id, occurred_at)`,
  `(user_id, occurred_at)`, `(assistant_id, occurred_at)`.
  Привязка к KB: `query_embedding` в поиске по KB и `document_embedding` — к своей KB; `chat_answer` и
  `query_embedding` чата — к ассистенту (KB ассистента несколько, деление токенов между ними было бы выдумкой).
- **Права runtime-роли (поправка к ADR-024):** `SELECT`, `INSERT` и `UPDATE` **только** колонок
  `estimated_cost`, `price_id`, `cost_calculated_at` (колоночный grant; `RESTRICTED_TABLES` в
  `infrastructure/db/roles.py` получает поддержку списка колонок). Факты события (токены, кто, когда) неизменяемы;
  `DELETE` — только владелец схемы (retention).
- **`model_prices`** — прайс-лист: `provider_type`, `model_id`, `match` (`exact` | `prefix`),
  `min_prompt_tokens` (0; ступень длинного контекста, как у Haiku 5.5 свыше 100 000), `input_per_mtok`,
  `cached_input_per_mtok`, `cache_write_per_mtok`, `output_per_mtok` (`numeric(12,6)`), `currency`,
  `effective_from`, `effective_to` (`NULL` = действует), `source` (`builtin` | `admin`), `updated_by`. Изменение
  цены закрывает старую строку (`effective_to`) и создаёт новую — история не переписывается. Цена события: та, что
  действовала в `occurred_at`; среди подходящих — `exact` раньше `prefix`, затем наибольший `min_prompt_tokens`
  ≤ `input_tokens`.
- **`ai_usage_rollups`** — агрегаты для графиков: `granularity` (`hour` | `day`), `bucket_start`, измерения
  `provider_id`, `provider_type`, `model_id`, `operation`, `status`, `assistant_id`, `user_id`,
  `knowledge_base_id`, суммы токенов, `compute_ms`, `event_count`, `tokens_unknown_count`,
  `estimated_cost numeric(24,12)`, `cached_savings numeric(24,12)` (разница цены обычного и кэшированного входа),
  `error_count`, `unpriced_input_tokens`/`unpriced_output_tokens`. Задача `usage.rollup` (beat раз в
  5 минут, очередь `maintenance`) пересчитывает окна «последние 2 часа» и «последние 2 дня» удалением и вставкой
  (события чата приходят с опозданием до таймаута генерации). Часовые строки хранятся 8 дней, дневные — до
  retention агрегатов. API берёт закрытые бакеты из rollups, а текущий час — из событий напрямую, поэтому расход
  виден сразу. Ориентир ТЗ (100 тыс. событий в день, 90 дней < 300 мс) проверяется нагрузочным тестом на 10 млн
  событий; материализованное представление не берём — его нельзя обновить по окну.
- **`provider_billing_settings`** — на провайдера: `admin_key_secret_id` (→ `secret_references`, вид
  `billing_admin_key`, ADR-016; в API write-only, только `key_configured`), `scope_filter` (OpenAI `project_id` /
  Anthropic `workspace_id`; пусто = вся организация у провайдера), `enabled`, `last_sync_at`,
  `last_sync_status`, `last_error_code`, `data_complete_until` (Anthropic `data_refreshed_at`; OpenAI — начало
  текущих суток UTC).
- **`provider_billing_costs`** — `provider_id`, `day` (UTC), `model_id NULL`, `line_item`, `token_type NULL`,
  `scope` (проект/workspace), `amount numeric(24,12)`, `currency`, `fetched_at`; `UNIQUE (provider_id, day,
  line_item, token_type, scope)`. Синхронизация перезаписывает дни своего окна целиком (удаление + вставка в одной
  транзакции): провайдер досчитывает дни задним числом.
- **Retention:** Instance Settings `USAGE_EVENTS_RETENTION_DAYS` (по умолчанию 400) и
  `USAGE_ROLLUPS_RETENTION_DAYS` (по умолчанию 1830, дневные агрегаты и billing-данные). CLI
  `maintenance prune-usage [--dry-run]` от имени владельца схемы, по образцу `prune-audit`.

### 4. Расчёт стоимости

Деньги — `numeric(24,12)` в БД и `Decimal` в коде, **без округления при хранении**: один эмбеддинг запроса к
дешёвой модели стоит порядка $0.00000014 и не должен превращаться в ноль. Округление — только при отображении
(клиент); в JSON суммы передаются **строками** (`"0.000000140000"`), чтобы не терять точность в JavaScript. float не
используется нигде, включая разбор ответов billing API.

```
uncached = input − cached_input − cache_write          (не меньше 0)
cost     = (uncached × input_per_mtok + cached_input × cached_input_per_mtok
            + cache_write × cache_write_per_mtok + output × output_per_mtok) / 10⁶   → USD, numeric(24,12)
```

- OpenAI: `cache_write` = 0; reasoning-токены уже внутри `output`.
- Anthropic: `cache_write` по цене записи 5 минут (запросы приложения кэш не задают; 1-часовой кэш — вне объёма);
  ступень Haiku 5.5 выбирается по `input_tokens` (все входные), как на странице цен.
- Нет цены у части токенов (например, у модели нет `cached_input_per_mtok`) → берётся `input_per_mtok`; нет строки
  цены → `estimated_cost = NULL`, в статистике «цена не задана».
- Локальные модели (Ollama, OpenAI-compatible): встроенная цена `0` по префиксу `*` для `provider_type=ollama`;
  администратор может задать свою ставку. `compute_ms` показывается отдельно.
- **Пересчёт:** `POST /usage/prices/recalculate {from, to}` → `202` и job `usage_recalculation` (новая таблица
  `usage_recalculation_jobs`, тип `usage` в `/jobs`, очередь `maintenance`): обновляет колонки стоимости событий
  батчами по 5 000 и перестраивает rollups периода. Один активный пересчёт на инсталляцию (`409
  usage_recalculation_running`), период ≤ 400 дней.
- **Итог «Потрачено»** за день и провайдера: billing-сумма, если день закрыт (`day < data_complete_until`), иначе
  оценка с пометкой `estimated`. Разбивка по пользователям, ассистентам и KB — всегда оценка (провайдер наших
  пользователей не знает).

### 5. Встроенный прайс-лист

Миграция `0024` вставляет `source=builtin`, `effective_from = 2026-12-05` цены из таблицы Context (OpenAI:
`gpt-5-nano`, `gpt-5-mini`, `gpt-5`, `text-embedding-3-small`, `text-embedding-3-large`; Anthropic:
`claude-haiku-5-5` с двумя ступенями, `claude-sonnet-5-5`, `claude-opus-5-5`; Ollama — `0`). Цены моделей вне
пресетов задаёт администратор. Обновление встроенных цен в новых версиях — новая миграция с новой датой, а не
правка старых строк; строки `admin` для той же модели главнее `builtin` с той же датой.

### 6. Billing API (фактические деньги)

- Порт `BillingProvider.fetch_costs(day_from, day_to, scope) -> BillingReport`; адаптеры
  `infrastructure/integrations/billing/openai.py` и `anthropic.py`. Ollama и OpenAI-compatible —
  `billing_not_supported`.
- **Хосты фиксированы:** `https://api.openai.com/v1` и `https://api.anthropic.com` — не `base_url` провайдера.
  Admin-ключ не уходит на прокси или произвольный адрес, даже если API-запросы провайдера идут через шлюз.
- Только через `SafeHttpClient`, новое назначение `EgressPurpose.BILLING` (поправка к ADR-007). Публичным хостам
  запись allowlist не нужна; примеры `CONFIG_FILE` показывают запись для инсталляций с выходом через внутренний
  прокси.
- OpenAI: `GET /v1/organization/costs`, `bucket_width=1d`, `group_by=line_item,project_id`, `project_ids` из
  `scope_filter`; `amount.value` разбирается из JSON как `Decimal` (не float), доллары; модель
  выделяется из `line_item` («gpt-5-mini, input»), иначе `model_id = NULL`.
- Anthropic: `GET /v1/organizations/analytics/cost` с `anthropic-beta: analytics-usage-cost-2026-08-24`,
  `time_bucket_width=1d`, `group_by=model,token_type`, `workspace_ids` из `scope_filter`; `amount` — центы / 100 =
  доллары (`Decimal`); `data_refreshed_at` → `data_complete_until`; HTTP 410 — перезапуск пагинации один раз.
  Beta-заголовок вынесен в константу; смена версии beta — правка адаптера с contract-тестом.
- **Расписание:** beat раз в час — окно «последние 3 дня» (Anthropic — 8 дней: правки задним числом); ручная
  синхронизация `POST /providers/{id}/billing/sync` (не чаще раза в 5 минут на провайдера, `429`). Очередь —
  существующая `connectors` (`worker`: есть сеть и секреты; индексация в `embeddings` и `ingestion` не задета).
  Полный ответ провайдера не хранится и не проксируется — только нормализованные строки.
- **Ошибки** (типизированные, в `last_error_code` и API): `billing_key_invalid` (401), `billing_forbidden` (403,
  ключ не admin / нет `read:analytics`), `billing_rate_limited`, `billing_unavailable`, `egress_denied`,
  `billing_not_supported`, `billing_invalid_response`.
- Billing API отдаёт расходы **всей организации у провайдера**. В API статистики у каждого провайдера —
  `billing_scope` (`organization` | `project:<id>` | `workspace:<id>`); руководство
  `docs/guides/usage-and-costs.md` рекомендует отдельный проект/workspace под PlummyKnowledge.

### 7. Права

- Новое право **`usage.read`** — статистика всей инсталляции; только роль Administrator (решение владельца 1). Каталог прав — миграция `0024`, SECURITY_MODEL §3.
- Прайс-лист: чтение `usage.read`, изменение и пересчёт — `providers.manage`. Billing-настройки: чтение
  `providers.read`, ключ, тест и синхронизация — `providers.manage`.
- Личная статистика (`/me/usage/*`) — только свои события, без новых прав, для любого вошедшего пользователя
  (решение владельца 2): токены, оценка стоимости, разбивка по ассистентам, свой лимит, если он задан. Фильтр
  `user_id` там не принимается (`422`).
- Уведомления (`/me/notifications`) — только свои, без новых прав.

### 8. Публичный API (только добавления 1.x)

| Метод | Путь | Право | Audit |
|---|---|---|---|
| GET | `/usage/summary` | `usage.read` | — |
| GET | `/usage/timeseries` | `usage.read` | — |
| GET | `/usage/breakdown` | `usage.read` | — |
| GET | `/usage/events` (cursor, ADR-014) | `usage.read` | — |
| GET | `/usage/export.csv` | `usage.read` | `usage.exported` |
| GET | `/usage/reconciliation` | `usage.read` | — |
| GET | `/usage/prices` | `usage.read` | — |
| POST, PATCH | `/usage/prices`, `/usage/prices/{id}` | `providers.manage` | `usage.price.created`, `usage.price.updated` |
| POST | `/usage/prices/recalculate` → `202` + job | `providers.manage` | `usage.recalculate.requested` |
| GET, PUT, DELETE | `/providers/{id}/billing` | `providers.read` / `providers.manage` | `provider.billing.key_set`, `provider.billing.removed` |
| POST | `/providers/{id}/billing/test`, `/providers/{id}/billing/sync` | `providers.manage` | `provider.billing.synced` (без сумм) |
| GET | `/me/usage/summary`, `/me/usage/timeseries`, `/me/usage/breakdown` (`group_by=assistant\|model`) | своя сессия | — |
| GET, POST, PATCH, DELETE | `/usage/limits`, `/usage/limits/{id}` | чтение `usage.read`, изменение `providers.manage` | `usage.limit.created`, `usage.limit.updated`, `usage.limit.deleted` |
| GET | `/me/notifications` (cursor), `/me/notifications/unread-count` | своя сессия | — |
| POST | `/me/notifications/{id}/read`, `/me/notifications/read-all` | своя сессия | — |

- Параметры: `from`, `to` — даты UTC (`to` включительно), период ≤ 400 дней (`timeseries` с `interval=hour` —
  ≤ 7 дней); `interval` ∈ {`auto`, `hour`, `day`, `week`, `month`}; `group_by` (`provider`, `model`, `operation`, `assistant`,
  `user`, `knowledge_base`, `status`, `error_code`) и `metrics` — закрытые `Literal`; фильтры
  `provider_id`, `model_id`, `assistant_id`, `user_id`, `knowledge_base_id`, `operation`, `status` (повторяемые).
  Часовой пояс отображения — забота клиента; `week` начинается в понедельник UTC.
- По макету `/admin/usage` (Stitch B5.15, ТЗ §3.8): `interval=auto` — сервер выбирает гранулярность по длине
  периода (≤ 2 дней — `hour`, ≤ 90 — `day`, ≤ 400 — `week`) и возвращает выбранную; `compare=previous` — тот же ряд
  за предыдущий период той же длины; `metrics=` — набор из `cost_total`, `cost_billed`, `cost_estimate`,
  `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `requests`, `errors`, `compute_ms`,
  `cached_savings`; у каждой денежной точки — `source` ∈ {`billed`, `estimate`, `mixed`} (сплошная или пунктирная
  линия). `cost_total` = billed за закрытые дни + estimate за остальные (§4).
- `breakdown` отдаёт на строку сумму за период, сумму за текущий календарный месяц, токены, спарклайн (≤ 31 точки)
  и лимит с его заполнением — одним запросом из rollups, без N+1.
- Дашборды макета не получают своих маршрутов: «Обзор», «Использование», «Расходы», «Кэширование промптов»
  (`cached_input_tokens`, `cached_savings`), «Локальные модели» (фильтр `provider_type=ollama,openai_compatible`,
  `compute_ms`), «Ошибки» (`metrics=errors`, `group_by=error_code`) — это параметры `timeseries`/`breakdown`;
  «Качество данных» — блок полноты ниже и `GET /usage/prices?unpriced=true` (модели с событиями без цены).
- Каждый ответ статистики содержит блок полноты: `currency`, `tokens_unknown_share`, `unpriced_token_share`,
  `billing` по провайдерам (`last_sync_at`, `data_complete_until`, `scope`, `status`).
- `summary` — итоги периода и предыдущего периода той же длины; `breakdown` — top N (≤ 50) + «остальные»;
  удалённые пользователи, ассистенты и KB возвращаются как `null` с подписью на клиенте.
- `export.csv` — ≤ 100 000 строк, лимит `usage_export` (5 в час на пользователя); ячейки, начинающиеся с
  `= + - @ \t \r`, экранируются префиксом `'`.
- Ошибки: `422` на неверный период/фильтр, `404` на чужие ID не требуется (фильтр по несуществующему ID даёт
  пустой результат), `409 usage_recalculation_running`, `409 billing_not_supported`, `503 secrets_not_configured`.

### 9. Лимиты расходов и уведомления (решение владельца 4)

- Таблица `usage_limits`: `scope` (`instance` | `provider` | `assistant` | `user`), `scope_id` (`NULL` для
  `instance`), `period` (`month`, календарный UTC), `amount numeric(24,12)`, `currency` (`USD`), **`hard bool`**,
  `thresholds smallint[]` (по умолчанию `{50, 80, 100}`), `notify_email bool` (по умолчанию `true`), `created_by`,
  `updated_by`; `UNIQUE (scope, scope_id)`. Таблица `usage_limit_alerts` (`limit_id`, `month`, `threshold`,
  `fired_at`; `UNIQUE (limit_id, month, threshold)`) — порог срабатывает один раз в месяц.
- **Расход для лимита — оценка в реальном времени** (billing приходит с задержкой до суток): сумма rollups за
  месяц + события открытого бакета по измерению лимита; кэш в Redis на 60 с, сброс при записи события, которое
  пересекает порог. Модели без цены лимит не расходуют — это видно в «Качестве данных».
- **Нежёсткий лимит** (`hard = false`): только уведомления на порогах, запросы идут дальше, в том числе сверх 100 %.
- **Жёсткий лимит** (`hard = true`): при расходе ≥ 100 % use case чата, поиска по KB и индексации проверяет лимит
  **до** вызова провайдера и отказывает: `429 usage_limit_reached` (новое значение в API_CONTRACTS; в SSE —
  событие `error` с этим кодом; job индексации — `failed` с этим кодом, без автоматических повторов; после смены
  месяца, увеличения или снятия лимита администратор перезапускает job через `/jobs`). Ответ, начатый до
  пересечения, не обрывается — поэтому фактический расход может немного превысить лимит. Проверяются все лимиты,
  которые касаются запроса: инсталляции, его провайдера, ассистента и пользователя. Тесты профилей и соединения
  администратора лимитом не блокируются.
- **Уведомления** при пересечении порога (задача `usage.limits.check` после rollup и сразу после записи события,
  пересёкшего порог):
  - **в системе** — строка в `notifications` каждому пользователю с `providers.manage`, а для лимита `user` — ещё и
    самому пользователю (его собственный лимит). Таблица `notifications`: `user_id`, `kind`
    (`usage_limit_threshold` | `usage_limit_reached` | `billing_sync_failed`), `params jsonb` (только ID, проценты
    и суммы, без текста запросов), `created_at`, `read_at`; хранение 90 дней. Колокольчик со счётчиком в шапке
    интерфейса опрашивает `unread-count` (раз в 60 с);
  - **по почте** — письмо тем же получателям через очередь `mail` и задачу `plummy.mail.send` с шаблонами (ADR-028),
    если `notify_email` и почта настроена; без почты — только уведомление в системе, без ошибки.
- Уведомление `billing_sync_failed` получают администраторы, если синхронизация провайдера не удалась 3 раза подряд.

### 10. Наблюдаемость

Метрика и периодическое предупреждение в логе: доля событий `tokens_unknown` по `provider_type` за час (сигнал, что
адаптер перестал получать usage). Задачи rollup и billing — в `/jobs` не попадают (служебные), их состояние — в
`provider_billing_settings.last_sync_*` и логах.

## Alternatives

| Вариант | Почему нет |
|---|---|
| Оценка токенов токенизатором (tiktoken и т. п.) | Нарушает главное требование: числа не от провайдера; плюс новая зависимость |
| Только billing API, без событий | Нет разбивки по пользователям, ассистентам и KB; данные с задержкой до суток; нет у локальных моделей |
| Только оценка, без billing API | Не видно реально начисленных денег, скидок и расходов других приложений на том же ключе |
| Деньги в целых микро-единицах (`bigint`) | Сверхмалые суммы ($0.00000014 за эмбеддинг запроса) округлялись бы в ноль и терялись в итогах |
| Хранить стоимость только в rollups, события без денег | Нельзя показать «по какой цене посчитано» в списке событий; пересчёт всё равно нужен |
| Материализованное представление вместо `ai_usage_rollups` | Обновляется только целиком: 10 млн строк раз в 5 минут; окно пересчёта нельзя ограничить |
| Писать usage в `generation_runs` и `ingestion_jobs` | Разные таблицы на каждый вид операции, embeddings чата и поиска некуда писать, агрегаты по UNION |
| Anthropic legacy `cost_report` | Помечен Legacy, недоступен Claude Enterprise; новый Analytics API — рекомендованный |
| Отдельная очередь `billing` | Лишний процесс ради нескольких запросов в час; `connectors` уже имеет сеть и секреты |
| Billing-запросы на `base_url` провайдера | Admin-ключ ушёл бы на прокси или шлюз, который администратор указал для обычных запросов |

## Consequences

- Порт `EmbeddingProvider.embed` меняет тип результата — внутренний интерфейс, все вызывающие места и фейковые
  провайдеры тестов обновляются в одном коммите. Публичный API только расширяется.
- Каждый вызов провайдера — одна вставка в отдельной транзакции (порядка миллисекунды); индексация с батчами по
  64–256 текстов даёт мало событий.
- Новая служебная нагрузка: rollup раз в 5 минут, billing раз в час на провайдера с ключом.
- Оценка и начисление расходятся по объективным причинам (скидки, налоги, расход других приложений, остановленные
  ответы OpenAI без usage, кэш Ollama) — UI показывает расхождение, а не скрывает его.
- `generation_runs.prompt_tokens/completion_tokens` остаются (SSE `message_complete.usage` не меняется).
- Пересечение с ADR-030: общие файлы `application/ai/ports.py`, `infrastructure/integrations/ai/ollama.py`,
  `core/network/policy.py`, `DEVELOPMENT_ROADMAP.md`; цепочка Alembic `0023` → `0024` — порядок согласован с
  сессией ADR-030, кто вливается вторым, перевешивает `down_revision`.

## Security considerations

- Admin-ключи billing — секреты ADR-016: шифруются до записи, write-only в API, не логируются, не попадают в audit
  и сообщения брокера (задача получает только `provider_id`), расшифровываются только в задаче синхронизации и в
  `billing/test`. Нет key ring → `503 secrets_not_configured`.
- Ключ уходит только на фиксированные официальные хосты по назначению `billing`; редиректы запрещены.
- Ответы billing API — недоверенный ввод: ограничение размера ответа, строгий разбор, суммы — `Decimal` с
  проверкой диапазона; наружу — только нормализованные строки и типизированные коды.
- В событиях нет текста запросов, ответов, документов и prompts — только ID. `usage.read` видит, кто сколько
  потратил, но не содержимое; доступ к диалогам по-прежнему только у владельца.
- `group_by`, `metric`, `interval`, фильтры — закрытые перечисления и UUID; SQL строится из фиксированных
  фрагментов, без интерполяции ввода.
- `/me/usage/*` берёт `user_id` только из `SecurityContext`.
- События append-only для runtime-роли (кроме трёх колонок стоимости); удаление — только владельцем схемы по
  retention.
- CSV-экспорт защищён от формул; лимит строк и частоты.
- Контрольные сценарии SC-01…SC-09 не меняются; новые проверки — в `tests/security_scenarios.py` (секрет billing не
  возвращается, `usage.read` обязателен, runtime-роль не может `UPDATE` токенов и `DELETE` событий).

## Implementation notes

План — [DEVELOPMENT_ROADMAP.md, Фаза 17](../DEVELOPMENT_ROADMAP.md). Коммиты (ТЗ §8): 17.1 usage в портах и
адаптерах; 17.2 миграция `0024`, запись событий, rollups, retention; 17.3 прайс-лист, расчёт, пересчёт; 17.4 API
статистики; 17.5 billing-синхронизация и фейковые billing-серверы в `deploy/e2e`; 17.6 личная статистика; 17.7 документация; 17.8 лимиты расходов и уведомления. Frontend (`/admin/usage`, «Мой расход», уведомления; Stitch B5.15, B3.1, A7.1) — отдельная задача.

## Related documents

- [docs/specs/ai-usage-and-costs.md](../specs/ai-usage-and-costs.md) — ТЗ
- [ADR-002](0002-modular-monolith-and-layering.md), [ADR-007](0007-network-access-and-local-llm.md),
  [ADR-014](0014-list-pagination.md), [ADR-016](0016-secret-encryption.md),
  [ADR-024](0024-database-owner-and-runtime-roles.md), [ADR-025](0025-semver-and-contract-stability.md)
- [DATABASE_SCHEMA.md §6.4, §7.4](../DATABASE_SCHEMA.md), [API_CONTRACTS.md](../API_CONTRACTS.md),
  [SECURITY_MODEL.md](../SECURITY_MODEL.md), [docs/design/stitch-prompt.md](../design/stitch-prompt.md) (B5.15)

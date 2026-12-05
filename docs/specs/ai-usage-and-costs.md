# ТЗ: учёт расходов токенов и их стоимости

Статус: **черновик ТЗ для backend**. Перед кодом обязателен [ADR-031](../adr/0031-ai-usage-and-cost-accounting.md) (`Proposed` → согласование владельцем; план — [Фаза 17](../DEVELOPMENT_ROADMAP.md)): задача
меняет схему БД, публичный API (ADR-025), каталог прав и сетевую политику (ADR-007).

Исполнитель: backend-разработчик (отдельная сессия). Frontend и дизайн — не в этой задаче: экраны описаны в
[docs/design/stitch-prompt.md](../design/stitch-prompt.md) (раздел B5.15), реализация UI — после макетов Stitch.

## 1. Цель

Администратор видит, сколько токенов израсходовала инсталляция и сколько это стоило: в целом, по дням, по
провайдерам и моделям, ассистентам, пользователям, базам знаний и видам операций — с графиками и сравнением
периодов.

**Главное требование владельца: только реальные данные провайдера.** Это значит:

- **Токены** — только те числа, которые провайдер вернул в ответе на конкретный запрос (`usage` у OpenAI и
  Anthropic, `prompt_eval_count`/`eval_count` у Ollama). Никакой оценки токенизатором на нашей стороне. Если
  провайдер числа не вернул — запрос учитывается с пометкой «токены неизвестны», а не с выдуманной оценкой.
- **Деньги** — два слоя, в интерфейсе всегда различимые:
  1. **Фактически выставленная стоимость** — из billing API провайдера (OpenAI Costs API, Anthropic Cost Report
     API). Это деньги, которые провайдер действительно начислил. Нужен отдельный admin-ключ организации у
     провайдера; данные приходят с задержкой (обычно часы) и только по дням, без привязки к нашим пользователям.
  2. **Расчётная стоимость** — реальные токены из ответа × цена модели из прайс-листа. Нужна, чтобы разложить
     деньги по пользователям, ассистентам и базам знаний и видеть расход сразу, а не через сутки. Цена берётся из
     прайс-листа в БД, который редактирует администратор; каждая цифра хранит, по какой цене посчитана.
  Сверка: по дням и моделям показываем «расчёт» и «начислено провайдером» рядом и расхождение в процентах.
- **Локальная модель (Ollama, OpenAI-compatible сервер)**: токены — из ответа локального сервера
  (`prompt_eval_count`, `eval_count`; для OpenAI-compatible — `usage`, если сервер его отдаёт), плюс время
  вычисления (`total_duration`, `eval_duration` у Ollama). Денег провайдер не выставляет: стоимость `0`, если
  администратор не задал свою ставку (см. §5.3). Billing API у локальных моделей нет.

## 2. Что уже есть (проверено на `e4f7a05`)

- `UsageReport(input_tokens, output_tokens)` в `application/ai/ports.py`; адаптеры заполняют его для чата:
  OpenAI (`stream_options.include_usage`), Anthropic (`message_start`/`message_delta`), Ollama
  (`prompt_eval_count`/`eval_count`).
- `generation_runs.prompt_tokens/completion_tokens` (DATABASE_SCHEMA §6.4), SSE `message_complete.usage`.
- **Нет:** usage у embeddings (индексация документов, эмбеддинг поискового запроса в чате и поиске по KB, тесты
  профилей), кэшированных токенов и reasoning-токенов, цен, денег, агрегатов, billing API, API статистики.

## 3. Объём работ

### 3.1 Сбор usage со всех вызовов провайдеров

- Расширить `UsageReport`: `input_tokens`, `output_tokens`, `cached_input_tokens` (OpenAI
  `prompt_tokens_details.cached_tokens`; Anthropic `cache_read_input_tokens`), `cache_write_tokens` (Anthropic
  `cache_creation_input_tokens`), `reasoning_tokens` (OpenAI `completion_tokens_details.reasoning_tokens`),
  `compute_ms` (Ollama `total_duration`), `provider_request_id` (заголовок `x-request-id` / `request-id`, если
  есть). Все поля необязательные.
- `EmbeddingProvider.embed` возвращает usage: OpenAI `usage.prompt_tokens`, Ollama `/api/embed`
  `prompt_eval_count`, OpenAI-compatible — если есть. Порт меняется без SDK, в рамках ADR-002.
- Учитываемые операции (`operation`): `chat_answer`, `query_embedding` (чат и поиск по KB),
  `document_embedding` (индексация, по батчам), `connection_test`, `embedding_profile_test`. Если в коде есть
  другие вызовы LLM (например, генерация заголовка диалога) — учесть их отдельным видом.
- Неуспешные и остановленные запросы тоже учитываются, если провайдер вернул usage (за них платят). Остановка
  пользователем: сохранить то, что пришло до остановки; если usage не пришёл — `tokens_unknown`.
- Запись usage не должна ломать основной сценарий: ошибка записи логируется (без содержимого) и не роняет ответ
  чата или задачу индексации. Для индексации запись идемпотентна при повторе job (ключ — job + батч + attempt).

### 3.2 Хранение

Новые таблицы (миграция `0023` или следующая свободная — сверить с веткой ADR-030, где занят `0023`):

- `ai_usage_events` — одно событие на вызов провайдера, append-only для runtime-роли (как `audit_logs`, ADR-024):
  `occurred_at`, `operation`, `provider_id`, `provider_type`, `model_id` (строкой — история переживает удаление
  модели), `model_config_id`/`embedding_profile_id` (FK `SET NULL`), `user_id` (`SET NULL`), `assistant_id`,
  `conversation_id`, `knowledge_base_id`, `document_id`, `job_id` (все `SET NULL`), токены из §3.1,
  `tokens_unknown bool`, `status` (`succeeded` | `failed` | `cancelled`), `estimated_cost numeric(24,12)` (без
  float: одиночный запрос к дешёвой модели стоит доли цента, например $0.00000014, и не должен округляться до нуля), `currency` (`USD`), `price_id` (FK на прайс, которым посчитано, или `null` — «цены
  нет»), `provider_request_id`.
  **Никакого текста** запросов, ответов, документов и prompts (SECURITY_MODEL: приватные prompts не пишутся).
- `model_prices` — прайс-лист: `provider_type`, `model_id` (точное имя или префикс с явным флагом),
  `input_per_mtok`, `cached_input_per_mtok`, `cache_write_per_mtok`, `output_per_mtok` (decimal), `currency`,
  `effective_from`, `effective_to`, `source` (`builtin` | `admin`), `updated_by`. История цен не переписывается:
  новая цена — новая строка с датой. Расчёт берёт цену, действовавшую в момент `occurred_at`.
- `provider_billing_costs` — данные billing API: `provider_id`, `day` (UTC), `model_id` или `line_item`,
  `amount numeric(24,12)`, `currency`, `project_or_workspace`, `fetched_at`. Перезапись дня при повторной синхронизации
  (провайдер досчитывает дни задним числом).
- `provider_billing_settings` — на провайдера: зашифрованный admin-ключ (ADR-016, write-only в API),
  `scope_filter` (OpenAI `project_id` / Anthropic `workspace_id`), `enabled`, `last_sync_at`,
  `last_sync_status`, `last_error_code`.
- Агрегаты для графиков: дневные (и часовые за последние 7 дней) — материализованная таблица, которую
  обновляет задача, или запросы по индексам; выбрать в ADR по объёму (ориентир: 100 тыс. событий в день, график
  за 90 дней < 300 мс).
- Retention событий — настройка Instance Settings (по умолчанию 400 дней), очистка CLI
  `maintenance prune-usage` по образцу `prune-audit`; агрегаты по дням хранятся дольше.

### 3.3 Встроенный прайс-лист

- Стартовые цены для моделей из рекомендаций (`chatPresets.ts`, `embeddingPresets.ts`: GPT-5 nano/mini/GPT-5,
  Claude Haiku/Sonnet/Opus, `text-embedding-3-small/large`) как `source=builtin` с датой. Цены **сверить с
  официальными страницами цен провайдеров на дату реализации** и указать дату и ссылку в ADR; не придумывать.
- Администратор может изменить цену или задать цену любой модели (свои договорные скидки, OpenAI-compatible
  сервисы). Модель без цены: события пишутся, стоимость `null`, в статистике — «цена не задана».
- Пересчёт: после изменения цены `POST /usage/prices/recalculate?from=…` пересчитывает расчётную стоимость
  событий за период (Celery job, наблюдаемая в `/jobs`), с записью в audit.

### 3.4 Billing API провайдеров (фактические деньги)

- OpenAI: `GET /v1/organization/costs` (admin key `sk-admin-…`), группировка по `line_item` и `project_id`;
  дополнительно `GET /v1/organization/usage/completions` и `/embeddings` для сверки токенов. Anthropic:
  `GET /v1/organizations/cost_report` и `/v1/organizations/usage_report/messages` (admin key `sk-ant-admin…`).
  Точные пути, параметры и пагинацию сверить с документацией провайдеров на дату реализации.
- Только через `SafeHttpClient`; новое назначение allowlist `billing` (ADR-007), записи для `api.openai.com` и
  `api.anthropic.com` в примерах `CONFIG_FILE`.
- Celery beat: синхронизация раз в час за последние 3 дня + ручная «Обновить сейчас»; очередь — существующая
  `connectors` или отдельная (решить в ADR, не занимать пул индексации).
- Billing API отдаёт расходы **всей организации у провайдера**, включая другие приложения. Поэтому:
  `scope_filter` по проекту/workspace, в UI явная подпись «весь аккаунт провайдера» или «проект X», рекомендация в
  руководстве — завести под PlummyKnowledge отдельный проект/workspace.
- Ошибки — типизированные коды: `billing_key_invalid`, `billing_forbidden` (ключ не admin), `billing_unavailable`,
  `billing_rate_limited`, `egress_denied`, `billing_not_supported` (Ollama, OpenAI-compatible).

### 3.5 Права

- Новое право `usage.read` — смотреть статистику всей инсталляции: роли Administrator и Auditor (вопрос владельцу,
  §7). `providers.manage` — прайс-лист и admin-ключи billing. Каталог прав — миграция и SECURITY_MODEL §3.
- Личная статистика пользователя («мой расход» на `/account`) — только свои события, без новых прав; по
  умолчанию **выключена** до решения владельца (§7).

### 3.6 Публичный API (только добавления, ADR-025)

Ориентир — уточнить в ADR и API_CONTRACTS; все маршруты в route inventory, snapshot OpenAPI в том же коммите.

| Метод | Путь | Право |
|---|---|---|
| GET | `/api/v1/usage/summary?from&to&…filters` — итоги и сравнение с прошлым периодом | `usage.read` |
| GET | `/api/v1/usage/timeseries?from&to&interval=hour\|day\|week\|month&group_by=provider\|model\|operation&metric=tokens\|cost` | `usage.read` |
| GET | `/api/v1/usage/breakdown?group_by=assistant\|user\|knowledge_base\|model\|provider\|operation` (top N + «остальные») | `usage.read` |
| GET | `/api/v1/usage/events` (cursor, ADR-014; без текста) | `usage.read` |
| GET | `/api/v1/usage/export.csv` (лимит строк, rate limit) | `usage.read` |
| GET | `/api/v1/usage/reconciliation?from&to` — по дням и моделям: расчёт, начислено, расхождение | `usage.read` |
| GET/POST/PATCH | `/api/v1/usage/prices` | чтение `usage.read`, изменение `providers.manage` |
| POST | `/api/v1/usage/prices/recalculate` → 202 job | `providers.manage` |
| GET/PUT/DELETE | `/api/v1/providers/{id}/billing` (ключ write-only) | `providers.read` / `providers.manage` |
| POST | `/api/v1/providers/{id}/billing/test`, `/billing/sync` | `providers.manage` |
| GET | `/api/v1/me/usage/summary`, `/me/usage/timeseries` (если владелец включит) | своя сессия |

Фильтры везде: период (UTC, граница — день; часовой пояс отображения передаёт клиент), провайдер, модель,
ассистент, пользователь, база знаний, операция. Ответ всегда содержит: `currency`, долю событий с
`tokens_unknown`, долю токенов без цены, `billing_last_sync_at` по провайдерам — чтобы UI честно показывал полноту
данных.

### 3.7 Audit и наблюдаемость

Audit: `usage.price.created/updated`, `usage.recalculate.requested`, `provider.billing.key_set/removed`,
`provider.billing.synced` (итог, без сумм в details — решить), `usage.exported`. Метрики: число событий без usage
по провайдерам (сигнал, что адаптер не получил usage).

### 3.8 Что нужно экрану «Аналитика» (по образцу аналитики платформы OpenAI)

Владелец хочет, чтобы аналитика выглядела как usage-дашборд платформы OpenAI: панель дашбордов и фильтров слева,
диапазон дат со стрелками «предыдущий/следующий период», гранулярность, большое число и график, лимиты расходов,
вкладки разбивки со спарклайнами. Макет — `docs/design/stitch-prompt.md`, раздел B5.15. API должен это обслуживать:

- `interval=auto|hour|day|week|month` (`auto` выбирает сервер по длине периода и сообщает выбранный);
  `compare=previous` — тот же ряд за предыдущий период той же длины.
- `metrics=` набор из `cost_total`, `cost_billed`, `cost_estimate`, `input_tokens`, `cached_input_tokens`,
  `output_tokens`, `reasoning_tokens`, `requests`, `errors`, `compute_ms`; у каждой точки ряда — признак
  `billed | estimate | mixed`, чтобы UI рисовал сплошную или пунктирную линию.
- Разбивка (`/usage/breakdown`): на строку — сумма за период, сумма за текущий календарный месяц, токены, лимит и
  его заполнение, **спарклайн** (до 31 точки) — одним запросом, без N+1.
- Дашборды: «Обзор», «Использование» (токены), «Расходы», «Лимиты», «Ошибки» (неуспешные вызовы по
  `error_code`: в `ai_usage_events` добавить `error_code`), «Кэширование промптов» (доля кэшированных токенов и
  экономия по разнице цен), «Локальные модели» (токены и время вычисления), «Качество данных» (доля запросов без
  токенов, модели без цены, состояние billing-синхронизации). Для каждого — эндпоинт или параметры существующих;
  решить в ADR.
- **Лимиты расходов** (на скриншоте владельца есть «Лимит расходов организации»): месячный лимит на всю
  инсталляцию, провайдера, ассистента или пользователя; режим «только уведомить» или «остановить новые
  запросы»; пороги уведомлений 50/80/100 % (письмо администраторам через существующую почту, ADR-028).
  Остановка — проверка в use case чата и индексации **до** вызова провайдера, код ошибки `usage_limit_reached`
  (новое значение в API_CONTRACTS и SSE). Лимит сравнивается с расходом по оценке в реальном времени (billing
  приходит с задержкой). Таблица `usage_limits`, маршруты `GET/POST/PATCH/DELETE /api/v1/usage/limits`
  (`providers.manage` на изменение), audit `usage.limit.*`. Если владелец решит отложить — отдельная фаза, но
  схему событий проектировать с учётом лимитов.

## 4. Безопасность

- Admin-ключи billing — секреты ADR-016, не логируются, не возвращаются, доступ к ним только у задачи синхронизации.
- `usage.read` видит, кто из пользователей сколько потратил, но не видит содержимого запросов: в событиях нет
  текста, только ID. Доступ к диалогам по-прежнему только у владельца диалога.
- Фильтры и `group_by` — только из закрытого списка значений (никакой динамической SQL-сборки по вводу).
- Экспорт CSV защищён от CSV-инъекций (значения, начинающиеся с `= + - @`).
- Billing-запросы — только к allowlist; ответы провайдера наружу не проксируются, только типизированные коды.

## 5. Детали расчёта

5.1. `estimated_cost = input × in + cached_input × cached_in + cache_write × cache_write_price + output × out`
(цены за 1 млн токенов, `input` без кэшированных, если провайдер считает их отдельно — по правилам провайдера,
описать в ADR для каждого типа). Хранение и расчёт — `Decimal`/`numeric(24,12)`, без float; округление только при отображении.

5.2. Валюта — USD (как у провайдеров). Мультивалютность и курс — вне объёма.

5.3. Локальные модели: цена `0` по умолчанию; администратор может задать свою ставку за 1 млн токенов (например,
чтобы учитывать стоимость сервера). Время вычисления `compute_ms` показывается отдельно.

5.4. Если billing-данные за день есть, итог «Потрачено» в UI берётся из них; расчёт — для разбивки и для дней без
billing-данных (с пометкой «оценка»).

## 6. Тесты (CLAUDE.md §12)

- Адаптеры: парсинг usage (включая cached/reasoning/cache_write) для OpenAI, Anthropic, Ollama,
  OpenAI-compatible без usage → `tokens_unknown`; embeddings usage; контрактные тесты на записанных ответах.
- Запись событий: чат успешный / остановленный / с ошибкой провайдера; повтор job индексации не дублирует события;
  сбой записи не ломает ответ.
- Расчёт стоимости: цена по дате, модель без цены, локальная модель, пересчёт; точность `numeric` на сверхмалых суммах ($0.00000014).
- Billing: синхронизация (фейковый провайдер в `deploy/e2e`), перезапись дня, неверный/не-admin ключ, egress
  denied, rate limit, scope_filter.
- API: фильтры, группировки, пустой период, граница периода, cursor, экспорт CSV (инъекции, лимит).
- Права: без `usage.read` — 403 на всё; `/me/usage` возвращает только свои данные (чужой `user_id` в фильтре
  игнорируется/отклоняется); секреты billing не возвращаются; runtime-роль не может UPDATE/DELETE событий.
- Миграции: чистая БД и upgrade path; производительность агрегатов на 10 млн событий (ориентир §3.2).

## 7. Вопросы владельцу (решить до кода, записать в ADR)

1. Кто видит статистику всей инсталляции: Administrator и Auditor, или только Administrator?
2. Нужна ли пользователям личная статистика «мой расход» на `/account`?
3. Готовы ли вы выдавать admin-ключи OpenAI/Anthropic для фактических сумм (они дают доступ к биллингу
   организации у провайдера), или достаточно расчёта по реальным токенам и прайс-листу?
4. Лимиты расходов (§3.8): делать в этой фазе или следующей? Режим «остановить новые запросы» нужен, или только
   уведомления?
5. Срок хранения детальных событий (по умолчанию 400 дней).

## 8. Порядок работы и готовность

1. ADR-031 `Proposed` + план фазы в DEVELOPMENT_ROADMAP + ответы на §7 → согласование владельцем. **Без кода.**
2. Отдельные коммиты: (а) usage в портах и адаптерах; (б) миграция и запись событий; (в) прайс-лист и расчёт;
   (г) API статистики; (д) billing-синхронизация; (е) личная статистика (если согласована).
3. Каждый коммит: тесты, `ruff`, `mypy`, snapshot OpenAPI, route inventory, DATABASE_SCHEMA, API_CONTRACTS,
   SECURITY_MODEL, CHANGELOG `Unreleased`, руководство `docs/guides/usage-and-costs.md` (как получить admin-ключ,
   выделенный проект/workspace).
4. Frontend не трогать: экран `/admin/usage` реализуется отдельно по макетам Stitch.

# Test coverage

Все прогоны — 2026-12-05, на изолированном Compose-проекте `plummy-audit` (своя PostgreSQL + pgvector, Redis,
versitygw S3), код этой ветки смонтирован в контейнеры. Production и рабочие данные не использовались.

## Результаты прогонов

| Проверка | Команда (кратко) | Результат |
|---|---|---|
| Backend: unit, API, integration, contract, security | `pytest` в контейнере `backend` | **2292 passed, 3 skipped** (9 мин 53 с) |
| Пропуски | Docling-тесты (нет extra `ingestion` в образе), 2 live-теста провайдеров (`LIVE_PROVIDER_TESTS` не задан) | Ожидаемо |
| Ingestion: Docling, изолированный парсер, враждебные файлы | `pytest tests/ingestion tests/unit/test_isolated_parser.py tests/unit/test_hostile_files.py` в образе `worker-ingestion`, `--network none` | **79 passed** |
| Новые regression tests SEC-01 | `-k part_headers` | **2 passed** |
| Ruff lint / format | `ruff check`, `ruff format --check` | Чисто / 410 файлов отформатированы |
| mypy (strict) | `mypy` | Success, 270 файлов |
| Frontend: Vitest | `vitest run` (полный набор) | **355 passed, 2 failed** — нестабильно, см. QA-01 |
| Frontend: ESLint, `tsc --noEmit` | `npm run lint`, `npm run typecheck` | Чисто |
| pip-audit 2.10.1 (все extras, `uv.lock`) | как в CI | 0 известных уязвимостей |
| npm audit | runtime / всё | 0 / 1 low (`minimatch`, dev) |
| Bandit 1.8.6 (`-ll`) | по `src` | 5 medium (4 × B608 на константах SQL, 1 × B314 — SEC-07), 0 high |
| Динамическая проверка SEC-02 | потомок с `env={}` читает `/proc/<ppid>/environ` | Подтверждено |

Не запускались в аудите: E2E Playwright, production smoke, restore drill, Trivy — выполняются в CI; DAST,
Schemathesis, fuzzing, нагрузочные тесты, RAG evaluation с живыми моделями — не выполнялись нигде в рамках
аудита.

## QA-01 — нестабильные frontend-тесты (P4)

В трёх полных прогонах упали разные тесты: 7 файлов при параллельно идущем backend-наборе, затем 2 файла на
свободной машине (`audit.test.tsx › narrows to one person…`, `knowledge.test.tsx › deletes after a
confirmation…`, `ActivatePage.test.tsx › takes the token from the fragment…`). Изолированно те же файлы — 14/14
в трёх прогонах подряд. Причина — умолчания Testing Library (`findBy*`/`waitFor` 1 с) при параллельном
выполнении файлов Vitest. Код приложения в аудите не менялся, значит нестабильность есть и на `a6e76f2`.
**Рекомендация:** `configure({ asyncUtilTimeout: 3000 })` в setup-файле тестов или ограничение
`maxWorkers` в CI; проверка — 10 полных прогонов подряд без падений.

## Покрытие по требованиям аудита

| Требование | Существующие тесты (примеры) |
|---|---|
| Авторизация всех маршрутов | `tests/unit/test_route_inventory.py`, `tests/integration/test_rbac_matrix.py` |
| IDOR: документы, viewer, оригинал PDF | `test_documents_api.py`, `test_source_viewer.py`, `test_original_file.py` |
| Чужие диалоги и генерации | `test_conversations_api.py`, `test_chat_stream.py` |
| Неавторизованные чанки не попадают в LLM | `test_chat_stream.py::test_only_the_assistants_knowledge_bases_reach_the_model`, SC-01 |
| Выдуманные citation ID | `tests/unit/test_retrieval_context.py`, `test_chat_send.py` |
| Экранирование контекста (prompt injection, структурно) | `tests/contract/test_ai_providers.py::test_context_is_escaped_so_documents_cannot_break_out_of_their_block`, `test_hostile_documents.py`, `test_source_sync.py::test_sc08_…` |
| SSRF | `test_network_policy.py`, `test_safe_http_client.py`, `test_safe_http_redirects.py`, `test_network_egress.py` |
| Враждебные файлы (XXE, bomb, zip slip, макросы) | `test_file_inspection.py`, `test_hostile_files.py`, `test_hostile_documents.py` |
| Утечки в логах | `test_log_canaries.py` |
| Сессии, CSRF, отзыв | `test_auth_api.py`, `test_account_api.py` |
| Лимиты запросов | `test_rate_limiter.py`, `test_general_limit.py`, upload/chat/search лимиты |
| Повторные jobs без дублей | `test_indexing.py`, `test_ingestion_task.py` |
| Удалённые документы не находятся | `test_retrieval.py`, `test_documents_api.py` |
| Миграции (чистая БД и upgrade) | `test_migrations.py`, upgrade path в CI |
| Роли БД | `test_database_roles.py` |
| Контрольные сценарии SC-01…SC-09 | `tests/security_scenarios.py` (трассировка проверяется в CI) |

## Новые тесты аудита

| Тест | Что воспроизводит | Результат |
|---|---|---|
| `test_document_upload.py::test_part_headers_are_capped[oversized_header]` | Часть со строкой заголовка 1 МБ | `422 malformed_multipart`, storage пуст — passed |
| `test_document_upload.py::test_part_headers_are_capped[too_many_headers]` | Часть с 20 заголовками | то же — passed |

Честная оговорка: на зафиксированной `python-multipart 0.0.34` эти тесты проходили бы и без правки — они
закрепляют поведение, а не воспроизводят дефект текущей сборки. Дефект проявлялся бы только на версии ниже, которую
раньше допускал `pyproject.toml`.

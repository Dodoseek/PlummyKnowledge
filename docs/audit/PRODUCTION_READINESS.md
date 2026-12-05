# Production readiness

Статусы: PASS — проверено в этом аудите (тест, код или конфигурация); PARTIAL — проверено частично или с открытой
находкой; FAIL — требование не выполнено; NOT TESTED — не проверялось; N/A — неприменимо. Неподтверждённых PASS
нет: где опора на CI, а не на прогон в аудите, это сказано.

## Security

| Пункт | Статус | Основание |
|---|---|---|
| Нет известных неисправленных P0 | PASS | Не обнаружено (с оговорками «Что не проверено» в SECURITY_AUDIT.md) |
| Нет неисправленных P1 без принятого риска | PASS | P1 не обнаружено |
| Все endpoints проверены на авторизацию | PASS | Инвентарь 110 маршрутов + `test_rbac_matrix.py` в прогоне аудита |
| IDOR | PASS | viewer, оригинал PDF, документы, диалоги, остановка генерации — 404 без доступа (тесты) |
| SQL injection | PASS | Ревью всех `text()`, Bandit B608 — только константы |
| SSRF | PASS | Ревью `SafeHttpClient` и политики, `test_network_egress.py`, unit-тесты политики |
| XSS | PASS | Нет `dangerouslySetInnerHTML`, Markdown без HTML/изображений, CSP |
| Безопасность загрузки | PARTIAL | Проверки до парсера — PASS; SEC-02 (права процесса разбора) открыта |
| RCE | PARTIAL | Нет shell/eval на путях входа; уязвимость парсера → БД (SEC-02) |
| CSRF | PASS | Origin + токен на небезопасных методах |
| Сессии (JWT не используется) | PASS | Серверные сессии, `__Host-` cookie |
| Секреты | PASS | Файлы `/run/secrets`, шифрование в БД (ADR-016), secret scan |
| Внешняя доступность | PASS | Только nginx 80/443 (конфигурация) |
| Сетевая изоляция | PARTIAL | `internal` для data/app — PASS; egress без сетевых ограничений (SEC-06) |
| Prompt injection | PARTIAL | Структурные меры и тесты — PASS; поведение модели не проверено; SEC-04 |
| Data exfiltration | PARTIAL | Контекст только из доступных KB — PASS; ссылки по клику (SEC-05) |
| Retrieval poisoning | PARTIAL | Изоляция между KB — PASS; внутри KB редактор доверен по модели |
| Ограничения LLM | PARTIAL | На пользователя — PASS; на инсталляцию нет (SEC-03) |
| Фоновые задачи | PASS | JSON, перепроверка состояния, идемпотентность (тесты jobs/indexing) |

## RAG

| Пункт | Статус | Основание |
|---|---|---|
| Документы корректно обрабатываются | PARTIAL | Text/CSV/XLSX — тесты прошли; Docling-тесты пропущены в образе без extra `ingestion` |
| Нет неконтролируемого дублирования chunks | PASS | `test_indexing.py` (повторные jobs) |
| Embeddings версионируются | PASS | Профиль на векторе, поиск по одному профилю |
| Retrieval релевантен | PARTIAL | Baseline 2026-11 (R@5 0,99, MRR 0,90); вес fusion подобран на том же наборе (RAG-01) |
| Retrieval соблюдает права | PASS | SC-01, SC-05 |
| Token budget | PARTIAL | Чанки — да; история вне бюджета (RAG-04) |
| Документы не являются инструкциями | PARTIAL | Экранированный блок и правила; поведение модели не измерено |
| Проверяемые источники | PASS | ID только из retrieval, фильтр в потоке |
| Цитаты соответствуют источникам | PASS | Программная связь chunk ↔ документ ↔ версия |
| Abstention | NOT TESTED | Генерация не оценивается (RAG-03) |
| Противоречивые/устаревшие документы | PARTIAL | Outdated не участвуют в поиске — PASS; поведение ответа на `conflict` не измерено |
| Удаление из индексов и кэшей | PASS | Purge и фильтр `deleted_at` в SQL; кэшей результатов нет |

## Infrastructure

| Пункт | Статус | Основание |
|---|---|---|
| Контейнеры без root | PASS | Dockerfile, `x-hardening` |
| Неиспользуемые порты не опубликованы | PASS | `compose.prod.yaml` |
| PostgreSQL/Redis недоступны извне | PASS | Сеть `data` `internal: true` |
| Object storage защищено | PASS | Только через API, ключи сервера, s3 во внутренней сети |
| Нет секретов в образах и Git | PASS | Secret scan (CI); секреты — файлы во время запуска |
| Resource limits | PARTIAL | cgroup-лимиты есть; у Redis нет `maxmemory` (INFRA-02) |
| Healthchecks | PASS | У всех сервисов |
| Backup и restore | NOT TESTED | Restore drill выполняется в CI, в аудите не запускался |
| CI/CD защищён | PASS | SHA-пины, минимальные permissions, нет `pull_request_target` |

## Performance

| Пункт | Статус |
|---|---|
| Baseline | PARTIAL — только retrieval на 36 документах |
| p50/p95/p99 | NOT TESTED |
| Производительность retrieval | PARTIAL |
| Память, CPU, БД, пулы | NOT TESTED |
| Конкурентная нагрузка | NOT TESTED |
| Нет критических bottlenecks без плана | PASS — план в PERFORMANCE_AUDIT.md |

## Testing

| Пункт | Статус |
|---|---|
| Все существующие тесты проходят | См. TEST_COVERAGE.md |
| Новые regression tests | См. TEST_COVERAGE.md |
| Security tests | См. TEST_COVERAGE.md |
| Integration tests | См. TEST_COVERAGE.md |
| E2E | NOT TESTED в аудите (CI) |
| Static analysis, type checking | См. TEST_COVERAGE.md |
| Dependency scanning | PASS — pip-audit: 0; npm audit runtime: 0, dev: 1 low |
| Container scanning | NOT TESTED в аудите (Trivy в CI) |
| RAG evaluation | NOT TESTED в аудите (baseline 2026-11) |
| Performance testing | NOT TESTED |

## Вывод

Система **не** может быть названа полностью production-ready по критериям задания: открыта SEC-02 (P2), не
проведены нагрузочное тестирование и оценка генерации. Для self-hosted установки с доверенными редакторами KB и
без синхронизации внешних документов от незнакомых авторов остаточный риск SEC-02 ниже; при подключении
Drive/SharePoint с внешними авторами SEC-02 стоит закрыть до запуска.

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

## Не исправлено в этом аудите (нужны решения владельца)

| ID | Почему не исправлено | Следующий шаг |
|---|---|---|
| SEC-02 / ARCH-02 | Меняет модель ролей БД (ADR-024) и требует миграции прав на существующих инсталляциях | ADR «роли БД и Redis ACL по процессам» (Proposed) |
| SEC-03 | Лимиты и бюджеты уже приняты в ADR-031, это его следующие шаги | Реализовать по roadmap ADR-031 |
| SEC-04, SEC-05 | Меняют поведение ответа и UX ссылок | Согласовать вариант (см. SECURITY_AUDIT.md) и проверить adversarial evaluation |
| SEC-06 / INFRA-01 | Политика хоста, вне репозитория | Добавить рекомендуемые правила в DEPLOYMENT.md |
| INFRA-02 | Меняет формат `redis_conf`, создаваемого `init-secrets.sh` (публичный контракт ADR-025) | Решение владельца; для существующих инсталляций — инструкция upgrade |
| RAG-01…03 | Нужен бюджет токенов на evaluation | Отдельная задача: held-out набор и harness генерации |
| PERF-01 | Нужны измерения | Нагрузочный тест по плану PERFORMANCE_AUDIT.md |

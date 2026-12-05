# Threat model (STRIDE)

Дополняет [SECURITY_MODEL.md §17](../SECURITY_MODEL.md) (пересмотр Фазы 12) взглядом аудита 2026-12-05. Одна
инсталляция — одна организация (ADR-012): угрозы между организациями не рассматриваются, разграничение между
пользователями и группами внутри организации — рассматривается.

## Границы доверия

```mermaid
flowchart LR
  subgraph Internet
    U[Браузер пользователя]
    IdP[OIDC IdP]
    P[LLM / embedding провайдеры]
    C[Google Drive / Microsoft Graph]
    SMTP[SMTP relay]
  end
  subgraph Host["Хост (compose.prod.yaml)"]
    N[Nginx TLS, CSP]
    subgraph app["сеть app (internal)"]
      API[backend: FastAPI + генерация SSE]
    end
    subgraph data["сеть data (internal)"]
      W[worker: индексация, коннекторы]
      WM[worker-mail]
      WI[worker-ingestion: разбор недоверенных файлов]
      S[scheduler]
      PG[(PostgreSQL + pgvector)]
      R[(Redis: брокер, лимиты)]
      S3[(S3 / local storage)]
    end
  end
  U -- HTTPS --> N --> API
  API -- egress через SafeHttpClient --> P
  W -- egress через SafeHttpClient --> P & C
  WM -- SMTP через egress policy --> SMTP
  API -- OIDC --> IdP
  API & W & WM & WI & S --> PG & R
  API & W & WI --> S3
```

Границы: (1) Интернет → Nginx; (2) Nginx → API (доверие `X-Forwarded-For` только от адреса Nginx);
(3) приложение → недоверенный документ (worker-ingestion, дочерний процесс); (4) приложение → LLM (данные
документов уходят провайдеру; ответ модели — недоверенный); (5) приложение → внешние API (SafeHttpClient).

## Акторы

| Актор | Возможности | Главные угрозы |
|---|---|---|
| Анонимный | Публичные маршруты: login, setup (с токеном), активация, сброс пароля, OIDC, health | Перебор паролей, enumeration, захват setup |
| Пользователь (`chat.use`) | Чат с доступными ассистентами, поиск в KB с `read` | IDOR, обход доступа к KB через чат/viewer, prompt injection, DoS расходами |
| Редактор KB (`write`) | Загрузка документов | Вредоносные файлы (RCE парсера, bomb), отравление retrieval своей KB, indirect injection |
| Автор внешнего документа | Файл в Drive/SharePoint, синхронизируемый в KB | То же, что редактор, но вне организации |
| Администратор | Всё, кроме Instance Settings и allowlist | Вне модели как злоумышленник; учтены ошибки конфигурации |
| Скомпрометированный провайдер | Ответы chat/embeddings | Вредоносный Markdown, ложные цитаты, большие ответы |
| Скомпрометированная зависимость | Код в процессе | Утечка через egress, доступ к БД |

## STRIDE по компонентам

| Компонент | S | T | R | I | D | E |
|---|---|---|---|---|---|---|
| Аутентификация | Argon2id, лимиты, fail closed; OIDC state+PKCE+nonce | — | audit login/failed | одинаковая ошибка для неизвестного email | лимиты по IP/email | — |
| Сессии | `__Host-` cookie, HttpOnly, SameSite=Lax | CSRF: Origin + токен | audit | токен не в URL и логах | — | роли только из сессии |
| KB и документы | — | права в каждом use case | audit изменений | фильтр доступа в SQL, 404 вместо 403 | лимиты upload | матрица ролей 110 маршрутов |
| Чат и RAG | — | ID цитат валидирует backend | `generation_runs` без текста | авторизация до retrieval; ссылки только из процитированных чанков (SEC-05 исправлено), история укорачивается (SEC-04 исправлено) | лимиты на пользователя и на инсталляцию (SEC-03, семафор) | инструментов у модели нет |
| Разбор файлов | — | неизменяемый оригинал по ключу сервера | статусы jobs | — | rlimits, таймауты, лимиты архивов | роль `plummy_ingest` и Redis ACL `ingestion` (SEC-02 исправлено, ADR-033) |
| Исходящие соединения | TLS-проверка, SNI исходного хоста | — | `network.egress.denied` | без path/query в логах | лимит ответа | сетевой фильтр — рекомендация DEPLOYMENT §7.2 (SEC-06) |
| Хранилище | — | ключи генерирует сервер | — | приватные объекты, доступ только через API | — | — |
| Redis | пароль (prod) | — | — | ключи лимитов без email в открытом виде | fail closed; `maxmemory` + `noeviction` (INFRA-02 исправлено) | у `worker-ingestion` свой ACL-пользователь (SEC-02 исправлено) |

## Основные сценарии атак и их статус

1. **Чужой документ по ID** (viewer, оригинал PDF, versions, reindex, delete) — 404 без доступа; покрыто
   `test_rbac_matrix.py`, `test_source_viewer.py`, `test_original_file.py`. Закрыто.
2. **Чанк недоступной KB в промпте** — scope из сессии, фильтр в SQL, ассистент требует доступа ко всем KB;
   SC-01, SC-05. Закрыто.
3. **SSRF через base_url провайдера / OIDC / SMTP / redirect коннектора** — SafeHttpClient, allowlist только в
   `CONFIG_FILE`; SC-02, `test_network_egress.py`. Закрыто.
4. **Вредоносный DOCX/XLSX (XXE, bomb, zip slip)** — отклоняется до парсера; `test_hostile_documents.py`. Закрыто.
5. **0-day парсера → БД** — ограничено ролью `plummy_ingest` (только таблицы извлечения) и Redis ACL (SEC-02, ADR-033).
6. **Indirect prompt injection → утечка** — контекст содержит только доступное пользователю; zero-click каналов
   нет; ссылки кликабельны только на адреса из процитированных чанков (SEC-05), ответы в истории укорачиваются и
   не считаются инструкциями (SEC-04). Поведение модели не измерено (RAG-03).
7. **Финансовый DoS** — ограничен на пользователя и общим семафором инсталляции (SEC-03); денежные лимиты — ADR-031 §9.
8. **Захват свежей инсталляции** — только с bootstrap token из файла на сервере; SC-03/SC-04. Закрыто.

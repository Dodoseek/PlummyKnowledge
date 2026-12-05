# ADR-032: Opening the Original PDF at the Cited Page

- **Status:** Accepted
- **Date:** 2026-12-05 (принят владельцем 2026-12-05)
- **Amends:** [API_CONTRACTS.md §7](../API_CONTRACTS.md) (открытый вопрос 3 — endpoint оригинала документа),
  [SECURITY_MODEL.md](../SECURITY_MODEL.md) §9 и §12 (отдача загруженного файла пользователю)

## Context

Ответ чата ссылается на фрагмент (`c1…cn`), а viewer (`…/chunks/{chunk_id}/view`) показывает текст фрагмента с
соседями как простой текст. Для PDF этого мало: пользователь хочет увидеть исходную страницу — таблицу, рисунок,
оформление, — особенно теперь, когда длинные PDF читаются из текстового слоя без таблиц и заголовков (коммит
«Read long PDFs from their text layer…»). Номер страницы PDF у фрагмента уже есть (`chunk.page_start`).

Оригинал хранится в storage (`document_versions.storage_key`, local FS или S3, [ADR-022](0022-s3-compatible-storage.md))
после проверок ingestion; API его не отдаёт. API_CONTRACTS §7 оставил вопрос 3 открытым: «нужен ли endpoint
скачивания оригинала и с какими заголовками безопасности».

Ограничения:

- документ — недоверенный ввод; отдать файл пользователю нельзя так, чтобы он исполнился в origin приложения
  (HTML/SVG, выданные за PDF, скрипты PDF);
- доступ — как у viewer: KB `read`, проверка на каждом запросе, недоступное неотличимо от несуществующего (404);
- публичный контракт 1.x ([ADR-025](0025-semver-and-contract-stability.md)) — только добавления (minor);
- без новых frontend-зависимостей без нужды ([ADR-003](0003-technology-stack.md)).

## Decision

### 1. Endpoint оригинала — только PDF

`GET /api/v1/documents/{document_id}/versions/{version_id}/file`

- Права и видимость — те же, что у `…/chunks/{chunk_id}/view`: `SecurityContext`, KB `read` на KB документа,
  документ не удалён, версия принадлежит документу и её оригинал ещё хранится (текущая версия или сохранённая
  по retention, как у viewer). Иначе 404 `not_found`, без различия «нет» и «нет доступа».
- Только версии, чей тип по содержимому — `application/pdf` (определён на ingestion по magic bytes, а не по
  имени). Для DOCX, XLSX, текста — 409 `original_not_viewable`: их «страницы» не совпадают с тем, что увидит
  пользователь, а Office-файл браузер не покажет.
- Тело — поток из `StorageProvider` (без загрузки 50 МБ в память); `Range` в первой версии не поддерживается.
- Use case в `application/documents` (бизнес-логика не в router), лимит запросов `general`.

### 2. Заголовки ответа

```
Content-Type: application/pdf
Content-Disposition: inline; filename*=UTF-8''<имя файла, RFC 5987>
X-Content-Type-Options: nosniff
Cache-Control: private, no-store
Content-Security-Policy: sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'
Cross-Origin-Resource-Policy: same-origin
```

- `nosniff` + фиксированный `application/pdf`: браузер не интерпретирует байты как HTML, даже если внутри
  polyglot (тип и так определён по первым байтам на ingestion, SECURITY_MODEL §9 «Polyglot»).
- `sandbox` без `allow-same-origin`: документ получает уникальный origin — скрипты PDF (если встроенный viewer их
  исполняет) не видят cookie и API приложения. Формы и навигация из PDF запрещены.
- Имя файла — только для отображения, экранируется (SECURITY_MODEL §9 «Имена файлов»).
- Nginx: отдельный `location` для `~ ^/api/v1/documents/[^/]+/versions/[^/]+/file$` с общими заголовками, но
  **без** общего CSP (`object-src 'none'` и `default-src 'self'` из `security-headers.conf` мешают встроенному
  PDF-viewer браузера); CSP этого ответа задаёт backend. `frame-ancestors` не нужен: файл открывается
  в новой вкладке, а не во фрейме.

**Проверка при реализации:** встроенные viewer'ы Chrome, Firefox и Safari должны показать PDF с этими
заголовками и перейти на `#page=N`. Chrome (2026-12-05) показывает PDF под этой CSP, открывает `#page=N` и
кириллическое имя из `filename*`; Firefox и Safari вручную пока не проверены. Если какой-то браузер не рендерит PDF под `sandbox`, решение пересматривается
до слияния (варианты: ослабить CSP только для этого ответа с обоснованием в SECURITY_MODEL или перейти
к варианту B ниже), а не ослабляется молча.

### 3. Viewer и чат

- `SourceViewResponse.version` получает поле `original_viewable: bool` (true для PDF) — аддитивно.
- В viewer (`/viewer` и боковая панель чата) у фрагмента PDF — кнопка «Открыть PDF на стр. N» / «Open PDF at
  page N» (N = `chunk.page_start`; без страницы — «Открыть PDF»). Она открывает в **новой вкладке**
  `…/file#page=N` (`rel="noopener noreferrer"`) — фрагмент `#page` понимают встроенные viewer'ы Chrome,
  Firefox (pdf.js) и Safari. Строки — в `src/i18n/locales/{en,ru}.json` ([ADR-029](0029-interface-localization.md)).
- Источник для цитаты по-прежнему — текст фрагмента, проверенный backend'ом; PDF — дополнительный вид, а не
  замена проверяемой цитаты.

### 4. Аудит

Открытие оригинала пишет событие `document.file_opened` (`actor`, `document_id`, `version_id`, `knowledge_base_id`,
IP, user agent; без имени файла и содержимого). В отличие от `document.viewed` (не пишется, SECURITY_MODEL §11):
файл целиком — это выгрузка документа, её администратор должен видеть в журнале. Новое событие — добавление
в публичный контракт (minor).

### 5. Контракт и проверки

- API_CONTRACTS: строка в таблице documents, раздел endpoint'а с заголовками, коды `not_found`,
  `original_not_viewable`; открытый вопрос 3 закрывается ссылкой на этот ADR. Snapshot OpenAPI обновляется,
  `openapi_compat.py --against-release` — без ломающих изменений.
- `tests/route_inventory.py` и матрица ролей SECURITY_MODEL §3.6 — новый маршрут.
- Тесты: доступ с KB `read`; без доступа к KB, удалённый документ, чужая версия, версия вне retention — 404;
  DOCX — 409; заголовки (CSP `sandbox`, `nosniff`, `no-store`, `inline` с экранированным именем); тело совпадает
  с загруженным файлом (local и S3); событие аудита без имени файла; frontend — кнопка только при
  `original_viewable`, ссылка с `#page=N` и `noopener`.

## Alternatives

- **B. pdf.js внутри приложения** (страница рендерится в боковой панели, подсветка фрагмента). Удобнее, но новая
  зависимость (~1–2 МБ), worker-скрипт в CSP (`worker-src`), собственная поверхность атаки парсера PDF в origin
  приложения. Можно вернуться к этому позже отдельным ADR, endpoint из §1 подойдёт и ему.
- **C. Растеризация страниц на сервере** (PNG страницы в worker-ingestion). Безопасно, но дорого по диску и
  времени индексации; текст в картинке не выделяется.
- **D. Отдавать любые форматы как вложение (`attachment`).** Скачивание DOCX/XLSX не помогает найти цитату и
  увеличивает выгрузку данных; можно добавить позже отдельным решением.
- **E. Не отдавать оригинал.** Оставляет пользователя без таблиц и оформления для PDF, прочитанных из текстового
  слоя.

## Consequences

- Пользователь видит исходную страницу PDF, на которую ссылается ответ, в привычном viewer'е браузера.
- Оригинал PDF становится доступен всем, у кого есть KB `read` (раньше — только текст фрагментов). Это то же
  множество людей, но полный файл: открытие пишется в аудит.
- Встроенный viewer браузера рендерит недоверенный PDF; изоляция — `sandbox`, уникальный origin и `nosniff`.
  Уязвимость самого viewer'а браузера остаётся риском браузера (как при открытии вложения из почты).
- Новый `location` в Nginx production-стека и проверка в smoke CI.

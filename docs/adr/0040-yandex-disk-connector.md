# ADR-040: Yandex Disk Connector

- **Status:** Accepted
- **Date:** 2026-12-07 (утверждено владельцем проекта вместе с планом: настройка только в интерфейсе, отзыв через
  `device_id`, интервал синхронизации по умолчанию 60 минут)

## Context

Организациям в России нужен третий внешний источник — Яндекс Диск. Каркас уже есть: источник одной KB, OAuth
Authorization Code + PKCE с одноразовым `state`, refresh token в vault, sync engine с checkpoint и reconciliation
([ADR-020](0020-google-drive-connector.md), [ADR-021](0021-microsoft-365-connector.md)), OAuth-клиенты
коннекторов настраиваются администратором в интерфейсе ([ADR-034](0034-connector-oauth-clients-in-database.md)).

Особенности Яндекса, которые нужно решить:

- Yandex ID — OAuth 2.0 с PKCE; refresh token заменяется новым при каждом обновлении; отозвать
  (`/revoke_token`) можно только токен, выданный для устройства (`device_id`), иначе — `unsupported_token_type`;
  отзыв устройства отзывает **все** его токены.
- Disk REST API (`cloud-api.yandex.net/v1/disk`) адресует ресурсы **путём**; `resource_id`, `sha256` и
  `revision` в ответах есть, но не документированы. Ленты изменений (аналога Changes API или Delta Query) нет.
- Загрузка — в два шага: `GET /resources/download` отдаёт ссылку `href` на `downloader.disk.yandex.ru` (или
  `downloader.dst.yandex.ru`), которая по документации требует тот же OAuth-токен и может перенаправить на
  `*.storage.yandex.net`.
- Приложения «Для доступа к API» не могут получить права `login:*`; имя учётной записи есть в `user` ответа
  `GET /v1/disk`.

## Decision

### 1. OAuth Yandex ID

- Поток — Authorization Code + PKCE (S256), как ADR-020 §1: тот же `state` в Redis, сверка сессии и прав в
  callback, redirect URI `PUBLIC_URL/api/v1/data-sources/oauth/callback`. `force_confirm=yes` — администратор явно
  выбирает учётную запись.
- Scopes: `cloud_api:disk.read` (обязательный) и `cloud_api:disk.info` (метка учётной записи и `revision`). Поле
  `scope` ответа token endpoint приходит, только если выдано меньше прав, чем запрошено: без него выданными
  считаются запрошенные. Нет `cloud_api:disk.read` — отказ `oauth_scope_missing` (полученный токен отзывается);
  нет `refresh_token` — `oauth_no_refresh_token`.
- Метка учётной записи — `user.display_name` и `user.login` из `GET /v1/disk` («Имя <login>»).
- Каждое обновление возвращает новый refresh token — он сохраняется в vault. `invalid_grant` и
  `unauthorized_client` при обновлении → credentials `revoked`, `connector_auth_revoked`.

### 2. Отзыв через `device_id`

- Каждый **старт OAuth** получает своё устройство: `device_id = sha256("plummy-device:" + code_verifier)[:32]`
  (32 hex-символа, Yandex принимает 6–50), `device_name = PlummyKnowledge`. `device_id` передаётся в authorize и
  в обмене кода; верификатор и так хранится в `state` до callback, отдельного поля в БД не нужно.
- Устройство не совпадает с ID источника намеренно: переподключение отзывает прежнюю связь, и общий `device_id`
  отозвал бы вместе с ней только что выданный токен.
- `disconnect`/`DELETE`: refresh token обменивается на access token и отзывается `POST /revoke_token` —
  Яндекс отзывает все токены устройства. `unsupported_token_type` (токен без устройства) → только локальное
  удаление, `revoked_at_provider: false` в audit; `invalid_grant` — уже недействителен. `capabilities.revoke = true`.
- Порты `OAuthClient.authorization_url` и `exchange_code` получают необязательный `device_id`; Google и Microsoft
  его игнорируют.

### 3. Сеть и загрузка

- `EgressPurpose.CONNECTOR`, `provider_type = yandex_disk`; хосты — `oauth.yandex.ru`, `cloud-api.yandex.net`,
  `downloader.disk.yandex.ru`, `downloader.dst.yandex.ru`, для redirect — `*.storage.yandex.net`. Всё через
  `SafeHttpClient`, без SDK.
- Заголовок Disk API — `Authorization: OAuth <token>` (общий `ConnectorTransport` получил параметр схемы).
- Ссылка `href` загрузки проверяется **до** запроса: `https`, хост из списка downloader'ов, порт 443 или не указан,
  без userinfo; иначе `connector_invalid_response`. Токен уходит на downloader, как требует документация;
  redirect на хранилище проверяется по ADR-007 §4 п.7 и `Authorization` на другой хост не получает. Query ссылки
  передаётся как есть и не логируется (httpx/httpcore в приложении — уровень WARNING).
- Адреса Яндекса фиксированы в коде. Секция `[connectors.yandex_disk]` в `CONFIG_FILE` (`auth_url`, `token_url`,
  `revoke_url`, `api_url`, `download_hosts`) — **только вне production**, для тестов; тогда ссылка загрузки может
  указывать на origin `api_url`.

### 4. Конфигурация только в интерфейсе

OAuth-клиент Яндекса (ClientID и Client secret) настраивается на `/admin/connectors` (ADR-034, право
`system.connectors.manage`, пароль администратора, секрет write-only в vault). Переменных `YANDEX_OAUTH_*` нет:
третий набор переменных окружения не нужен, когда есть интерфейс. `GET /system/settings` сообщает
`connectors.yandex_disk.configured`.

### 5. Источник, выбор папки и идентификаторы

- `POST /data-sources` с `type = yandex_disk`; без `sync_interval_minutes` интервал — **60 минут** (у Google и
  Microsoft остаётся 15): без ленты изменений каждая синхронизация с изменениями обходит папку заново.
- Picker: корень — одна запись «Yandex Disk» (`kind = drive`, выбирается как папка), ниже — вложенные папки со
  страницами по `offset` (100 на страницу).
- ID папок — `path:<base64url(path)>` (≤ 512 символов), файлов — `res:<resource_id>`; путь файла передаётся в новом
  поле `RemoteItem.locator`, по нему коннектор скачивает файл. Путь проверяется: начинается с `disk:/`, печатные
  символы, ≤ 4096. Ресурс без `resource_id` получает ID от пути.
- Ревизия файла — `md5`, иначе `sha256`; переименование без изменения содержимого не переиндексирует.

### 6. Синхронизация без ленты изменений

Sync engine не меняется. Курсор — «отпечаток» Диска: `rev:<revision>` из `GET /v1/disk` (или `none`, если
`revision` нет или `403`).

- Отпечаток не изменился — `get_changes` возвращает пустую страницу: Диск не обходится.
- Изменился (или `none`) — `ConnectorCursorInvalidError`: engine делает reconciliation — полный обход папки,
  скачиваются только файлы с новой ревизией, пропавшие файлы удаляются из индекса.
- Ошибки по статусу HTTP (текст ошибки Яндекса может содержать пути и не читается): `401` →
  `AccessTokenRejected`, `429` → `RateLimited`, `403` → `PermissionDenied`, `404` → `NotFound`, `413` →
  `FileTooLarge`, `507` → `QuotaExceeded`, `5xx`/`408`/`423` → `Transient`, прочее → `InvalidResponse`.

### 7. База данных

Миграция `0033`: CHECK `ck_data_sources_type` и `ck_connector_settings_source_type` принимают `yandex_disk`.
Downgrade отказывает, если такие строки есть.

### 8. Интерфейс

Карточка Яндекс Диска на `/admin/connectors` с шагами создания приложения на oauth.yandex.ru (тип «Для доступа к
API», платформа «Веб-сервисы», Redirect URI, права Диска); выбор провайдера «Yandex Disk» при создании источника;
тексты учётной записи, корня picker'а, широты токена и ошибок по провайдеру (en, ru).

### 9. Тестирование без живого Яндекса

- Unit и integration: `tests/fake_yandex.py` на loopback за `SafeHttpClient` (секрет клиента, одноразовые коды,
  PKCE, `device_id`, замена refresh token, отзыв устройства), настоящие PostgreSQL и Redis.
- E2E: stdlib-сервер `deploy/e2e/fake_yandex.py`, клиент вводится в браузере на `/admin/connectors`
  (`apps/e2e/tests/yandex.spec.ts`).

## Alternatives

| Вариант | Почему отклонён |
|---|---|
| Токены без `device_id` | Яндекс не отзывает их: disconnect удалил бы токен только локально, как у Microsoft |
| `device_id` = ID источника | Отзыв прежней связи при переподключении отзывал бы и новую |
| Переменные `YANDEX_OAUTH_*` | Настройка в интерфейсе (ADR-034) уже есть; ещё один набор переменных не нужен |
| Ежечасный полный обход без отпечатка | Лишние запросы к API, когда Диск не менялся |
| `GET /resources/last-uploaded` как лента изменений | Только недавно загруженные файлы, без удалений и переносов |
| Публичные ссылки (`public_key`) | Чтение без OAuth требует публикации папки — утечка документов наружу |
| Хранить пути как ID файлов | Переименование выглядело бы как удаление и добавление, с переиндексацией |

## Consequences

- Новый тип источника `yandex_disk` и миграция `0033`; `connector_settings` принимает `yandex_disk`.
- Порт OAuth получает `device_id`, `RemoteItem` — `locator`, `ConnectorTransport` — схему авторизации.
- Изменение на Диске попадает в индекс не раньше следующего запуска (по умолчанию час) или «Sync now».
- Обход папки при каждом изменении Диска стоит запросов листинга, но не загрузок неизменённых файлов.

## Security considerations

- Как ADR-020: одноразовый `state` с привязкой к сессии, PKCE, точный redirect URI; refresh token зашифрован и
  write-only, access token не хранится; внешние документы — недоверенный ввод.
- `cloud_api:disk.read` читает **весь Диск** учётной записи: UI показывает права и предупреждение; рекомендация —
  отдельная учётная запись с нужными папками.
- Токен передаётся только на фиксированные хосты Яндекса (API и downloader); ссылка загрузки проверяется до
  запроса; redirect на хранилище — без `Authorization`.
- Disconnect отзывает токены у Яндекса (устройство); неудача отзыва не оставляет токен в БД.
- В логах и audit нет токенов, кодов, `code_verifier`, путей, ссылок загрузки и содержимого файлов.

## Implementation notes

- `infrastructure/integrations/sources/yandex_common.py` (адреса, scopes, ошибки), `yandex_oauth.py`
  (`YandexOAuthClient`), `yandex_disk.py` (`YandexDiskConnector`); фабрика `HttpSourceProviderFactory`.
- `domain/sources.py`: `default_sync_interval(source_type)`; `application/sources/oauth.py`: `device_id(verifier)`.
- Тесты: `tests/unit/test_yandex_oauth.py`, `tests/unit/test_yandex_disk.py`,
  `tests/integration/test_yandex_sources.py`; E2E `apps/e2e/tests/yandex.spec.ts`.

## Related documents

[ADR-020](0020-google-drive-connector.md) · [ADR-021](0021-microsoft-365-connector.md) ·
[ADR-034](0034-connector-oauth-clients-in-database.md) · [ADR-007](0007-network-access-and-local-llm.md) ·
[ADR-016](0016-secret-encryption.md) · [API_CONTRACTS.md](../API_CONTRACTS.md) ·
[SECURITY_MODEL.md](../SECURITY_MODEL.md) · [DEPLOYMENT.md](../DEPLOYMENT.md) ·
[docs/guides/connectors.md](../guides/connectors.md)

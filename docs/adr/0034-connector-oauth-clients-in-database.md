# ADR-034: Connector OAuth Clients Configured in the Interface

- **Status:** Accepted
- **Date:** 2026-12-06 (утверждено владельцем проекта вместе с планом: «Утверждаю»)
- **Amends:** [ADR-006](0006-initial-setup-and-system-configuration.md) (ещё одно ограниченное исключение из
  «Instance Settings не меняются через API»), [ADR-020](0020-google-drive-connector.md) §2,
  [ADR-021](0021-microsoft-365-connector.md) §2 (источник OAuth-клиента коннектора)

## Context

OAuth-клиент Google Drive (`GOOGLE_OAUTH_CLIENT_ID/SECRET`) и приложение Entra ID Microsoft 365
(`MICROSOFT_OAUTH_TENANT_ID/CLIENT_ID/CLIENT_SECRET`) задаются только переменными окружения сервера. Без них
`POST /data-sources` отвечает `409 connector_not_configured`, и администратор организации, который работает только в
интерфейсе, не может подключить внешний источник: нужно идти к оператору сервера, править `.env` и перезапускать
сервисы. Владелец проекта требует, чтобы подключение внешних систем (Google Drive, Microsoft 365 и будущих
коннекторов) настраивалось прямо в интерфейсе — так же, как почта в [ADR-028](0028-setup-wizard-and-mail-settings.md).

## Decision

### 1. OAuth-клиенты коннекторов — в БД, переменные окружения приоритетны

- Новая таблица `connector_settings`, строка на тип источника (`type` — первичный ключ: `google_drive`,
  `microsoft_365`): `client_id`, `tenant_id` (только Microsoft 365, обязателен для него и запрещён для остальных),
  `client_secret_id` (→ `secret_references`, существующий вид `oauth_client_secret`, шифрование ADR-016),
  `updated_at`, `updated_by`.
- **Источник настроек** выбирается по типу: если для типа задана конфигурация сервера (`GOOGLE_OAUTH_*` или
  `MICROSOFT_OAUTH_*`), действует она, а настройка в интерфейсе только для чтения (`409
  connector_managed_by_server`). Иначе — строка `connector_settings`. Существующие инсталляции не меняются.
- Коннектор считается настроенным, когда есть источник настроек и `PUBLIC_URL` (redirect URI), как в ADR-020 §1.
  Это вычисляется на каждом запросе: OAuth start/callback, проверка, синхронизация и отзыв токенов строят клиента
  из текущих настроек (порт `SourceProviders`), а не один раз при старте процесса.
- Секрет клиента write-only: API отдаёт только `client_secret_configured`; в лог и audit не попадает. Без key ring
  (`SECRETS_KEYRING_FILE`) сохранить его нельзя (`503 secrets_not_configured`).
- `tenant_id` проверяется по правилам `MICROSOFT_OAUTH_TENANT_ID` (GUID или домен; `common`, `organizations`,
  `consumers` запрещены — один tenant организации, ADR-021 §1).
- **Сеть (ADR-007) не ослабляется:** адреса Google и Microsoft зашиты в коде; секция `[connectors.*]` в
  `CONFIG_FILE` по-прежнему только вне `production`. Интерфейс не задаёт адреса.

### 2. API — `/api/v1/connectors`

- Новое право `system.connectors.manage` (только системная роль Administrator; миграция добавляет его в каталог).
- `GET /connectors` — состояние каждого типа: источник (`server` | `database` | `null`), `configured`,
  `client_id`, `tenant_id`, `client_secret_configured`, `redirect_uri`, `public_url_configured`, `updated_at`.
- `PUT /connectors/{type}` — `client_id`, `tenant_id` (Microsoft 365), `client_secret` (пустой — оставить
  сохранённый; обязателен для нового клиента или tenant), `current_password` (повторный ввод пароля, как в ADR-028
  §2; администратор только с SSO меняет клиента через переменные окружения).
- `POST /connectors/{type}/delete` — удалить настройки (тоже с `current_password`; тело у `DELETE` поддерживают не
  все клиенты).
- Audit: `connectors.settings_updated`, `connectors.settings_deleted` (тип, сменился ли клиент; без секрета).
- **Смена клиента или tenant, удаление:** выданные старому клиенту refresh-токены новый клиент использовать не может.
  Учётные данные источников этого типа помечаются `revoked`, источники — `error` с `connector_auth_revoked`; их нужно
  подключить заново. Смена только секрета (ротация) подключения сохраняет.

### 3. Интерфейс

- Страница «Настройки → Внешние источники» (`/admin/connectors`, право `system.connectors.manage`): карточка на
  каждый провайдер с пошаговой инструкцией (где создать клиента, какой redirect URI вписать, какие scope и права),
  формой и признаком «Настроено / Настраивается на сервере / Не настроено».
- На странице базы знаний ошибка `connector_not_configured` объясняет, где это настроить, а пользователю с правом
  `system.connectors.manage` даёт ссылку на страницу.
- Новые коннекторы с OAuth добавляются той же схемой: тип в `connector_settings`, адаптер за `OAuthClient` и
  `DataSourceConnector`, карточка на странице.

## Alternatives

| Вариант | Почему нет |
|---|---|
| Оставить только переменные окружения | Противоречит требованию владельца; администратор зависит от оператора сервера |
| Хранить клиента в `CONFIG_FILE` и править файл из API | API получает запись в конфигурацию сервера — шире, чем нужно |
| Настройки в БД главнее окружения | Оператор сервера теряет возможность зафиксировать клиента; ломает существующие инсталляции |

## Consequences

- Администратор подключает Google Drive и Microsoft 365 без доступа к серверу.
- Клиент собирается на каждый запрос (чтение строки и расшифровка секрета) — дешёвая операция на фоне сетевых
  вызовов к провайдеру.
- `GET /system/settings` сообщает `configured` с учётом БД.

## Security considerations

- Компрометация учётной записи администратора позволяет подменить OAuth-клиента и получить новые refresh-токены
  при следующем подключении источника. Защита — отдельное право, повторный ввод пароля, audit и сброс подключений при
  смене клиента (старые токены не переходят новому клиенту).
- Секрет клиента шифруется до записи (ADR-016), не возвращается API и не логируется.
- Redirect URI по-прежнему вычисляется из `PUBLIC_URL`; клиент не может задать адрес возврата или адреса провайдера.

## Implementation notes

- Миграция `0029`: `connector_settings`, право `system.connectors.manage` для роли Administrator.
- `application/sources/providers.py`: `SourceProviders` (источник настроек, сборка `OAuthClient` и
  `DataSourceConnector` через порт `SourceProviderFactory`), use cases страницы.
- Инфраструктура: фабрика в `composition.py` (адреса из кода или `CONFIG_FILE` вне `production`).
- Маршруты внесены в `tests/route_inventory.py`, snapshot OpenAPI обновлён.

## Related documents

[ADR-006](0006-initial-setup-and-system-configuration.md) · [ADR-007](0007-network-access-and-local-llm.md) ·
[ADR-016](0016-secret-encryption.md) · [ADR-020](0020-google-drive-connector.md) ·
[ADR-021](0021-microsoft-365-connector.md) · [ADR-028](0028-setup-wizard-and-mail-settings.md) ·
[API_CONTRACTS.md](../API_CONTRACTS.md) · [SECURITY_MODEL.md](../SECURITY_MODEL.md)

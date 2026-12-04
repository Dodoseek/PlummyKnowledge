# ADR-027: Password Reset by Email

- **Status:** Accepted
- **Date:** 2026-12-03 (утверждено владельцем проекта вместе с планом Фазы 15)
- **Amends:** [ADR-013](0013-auth-session-strategy.md) (восстановление доступа), [ADR-007](0007-network-access-and-local-llm.md)
  (новое назначение исходящих соединений — почта)
- **Amended by:** [ADR-028](0028-setup-wizard-and-mail-settings.md) — настройки почты в БД (если не задан
  `SMTP_HOST`), письма отправляет отдельный `worker-mail` общей задачей `plummy.mail.send`.

## Context

Пользователь, забывший пароль, сейчас восстанавливает доступ только через администратора, а администратор — только
CLI на сервере (`plummy.cli admin reset-password`, [ADR-006](0006-initial-setup-and-system-configuration.md) §7).
Отправки почты в системе нет: ссылки активации ([ADR-015](0015-user-activation-links.md)) администратор передаёт
вручную. В [API_CONTRACTS.md §2.2](../API_CONTRACTS.md) уже зарезервированы `POST /auth/password/reset-request` и
`POST /auth/password/reset` («Вне 1.0», «только при наличии email infrastructure»), события audit
`auth.password.reset_requested` и `auth.password.reset`, в `GET /system/settings` — раздел `smtp.configured`.

Ограничения, которые решение обязано сохранить:

- Instance Settings — только на сервере (ADR-006): SMTP настраивается окружением и файлом секрета, не через API;
- все исходящие соединения проходят сетевую политику ADR-007 (allowlist, запрет внутренних и metadata-адресов,
  DNS pinning). SMTP — не HTTP, поэтому `SafeHttpClient` к нему неприменим напрямую, но обходить политику нельзя;
- сессии и CSRF — ADR-013 без изменений; одноразовые токены — как ADR-015 (в БД только хэш);
- вход по паролю может быть отключён ([ADR-026](0026-oidc-single-sign-on.md) §6), у SSO-пользователей пароля нет;
- публичный контракт 1.x ([ADR-025](0025-semver-and-contract-stability.md)): только добавления (minor).

## Decision

### 1. Почтовая инфраструктура: порт `MailSender` и адаптер SMTP

- Порт в `application/ports`: `MailSender.send(message: OutgoingMail) -> None`, где `OutgoingMail` — получатель,
  тема и текст (plain text). Application не знает про SMTP; тесты используют фейковую реализацию.
- Адаптер `infrastructure/mail/smtp.py` на stdlib `smtplib` и `ssl` — **без новых зависимостей**. Вызывается только из
  Celery-задачи (§4), поэтому синхронный клиент допустим.
- Instance Settings (окружение; секрет — файлом):

  | Переменная | Назначение |
  |---|---|
  | `SMTP_HOST` | Хост relay; без него почта выключена (`smtp.configured = false`) |
  | `SMTP_PORT` | По умолчанию `587` (`starttls`) или `465` (`tls`) |
  | `SMTP_SECURITY` | `starttls` (по умолчанию) или `tls` (implicit TLS). Значения «без шифрования» нет |
  | `SMTP_USERNAME`, `SMTP_PASSWORD_FILE` | Необязательная аутентификация; пароль — только файлом в production (как прочие секреты), `SecretStr`, не логируется |
  | `SMTP_FROM` | Адрес отправителя (обязателен при `SMTP_HOST`), например `PlummyKnowledge <kb@example.test>` |
  | `SMTP_CA_FILE` | Необязательный PEM с дополнительными доверенными CA (внутренний relay с корпоративным CA) |

  Черновые имена `PLUMMY_SMTP_*` из DEPLOYMENT.md заменяются на эти: остальные Instance Settings тоже без префикса.
- **TLS обязателен.** `starttls`: если сервер не объявил `STARTTLS` — отказ до `AUTH` и до передачи письма (защита от
  STARTTLS stripping). Контекст `ssl.create_default_context()` (+ `SMTP_CA_FILE`), проверка сертификата и имени хоста
  `SMTP_HOST`, TLS ≥ 1.2. Отключить проверку сертификата нельзя ни в одном окружении — dev и E2E используют свой CA
  через `SMTP_CA_FILE`. `AUTH` — только после установления TLS.
- **Сетевая политика ADR-007.** Новое назначение `EgressPurpose.MAIL` и схемы `smtp://host:port` (STARTTLS) и
  `smtps://host:port` (implicit TLS) — **только** для записей allowlist с `purposes = ["mail"]`; HTTP-клиенты по-прежнему
  принимают только `http`/`https`. Адаптер перед соединением:
  1. строит `EgressUrl` из `SMTP_HOST`/`SMTP_PORT`/`SMTP_SECURITY` и получает правило `EgressPolicy.rule_for(…, MAIL)`:
     без записи allowlist — только публичные адреса; внутренний relay — только по записи с `allowed_cidrs`;
  2. резолвит имя тем же `Resolver`, проверяет **все** адреса (`check_addresses`): link-local, metadata и адреса
     собственных сервисов платформы (PostgreSQL, Redis, storage) запрещены всегда;
  3. открывает TCP-соединение к уже проверенному IP (DNS pinning: подкласс `smtplib.SMTP`/`SMTP_SSL` с собственным
     `_get_socket`), а TLS проверяет по имени `SMTP_HOST` (SNI и hostname verification).
  Отказ политики — `EgressDeniedError`, задача не повторяется, audit-событие `network.egress.denied` — как у HTTP.
- Таймаут соединения и команд — 30 с; размер письма мал и фиксирован (шаблон).
- CLI `python -m plummy.cli mail check [--send-to <email>]`: проверка соединения, TLS и аутентификации (и, по флагу,
  тестовое письмо) — для настройки на сервере, по аналогии с `oidc check`.

### 2. Токен сброса

- 256 бит (`secrets.token_urlsafe(32)`), **TTL 30 минут** (константа). В БД — только SHA-256 в новой таблице
  `password_reset_tokens` (`user_id` PK → одна действующая ссылка на пользователя, `token_hash` UNIQUE,
  `created_at`, `expires_at`). Новый запрос заменяет прежний токен.
- Ссылка: `{PUBLIC_URL}/reset-password#token=<token>` — во фрагменте, как у активации (не уходит на сервер, в логи
  прокси и `Referer`). Без `PUBLIC_URL` почта считается не настроенной (как OIDC).
- Токен действителен, только если: не истёк; пользователь не удалён, `active`, имеет пароль; пароль не менялся после
  выдачи токена (`password_changed_at < created_at`). Токен одноразовый: удаляется в той же транзакции, что меняет
  пароль, под блокировкой строки пользователя (как ADR-015 §3).
- Токен существует только в worker и в письме: API его не видит, в сообщение Celery и в логи он не попадает (§4).
- Retention: истёкшие строки удаляет worker при каждом выпуске нового токена (уточнено при реализации: отдельная
  периодическая задача не нужна — строк не больше одной на пользователя, и в них только хэши).

### 3. API (minor 1.x)

- `POST /api/v1/auth/password/reset-request { "email": "…" }` — публичный, доверенный `Origin`, неизвестные поля → `422`.
  - **Всегда `202 Accepted` с пустым телом** для валидного по формату email — одинаково для существующего,
    несуществующего, отключённого, приглашённого и SSO-пользователя. Работа с пользователем — только в worker
    (§4), поэтому время ответа не зависит от существования учётной записи.
  - `422 validation_error` (`invalid_email`), `403 csrf_failed`, `429 rate_limited` + `Retry-After`,
    `503 service_unavailable` (Redis/брокер недоступен).
- `POST /api/v1/auth/password/reset { "token": "…", "password": "…" }` — публичный, доверенный `Origin`.
  - `204 No Content`: пароль установлен, **все сессии пользователя отозваны** (новая причина `password_reset`),
    новая сессия не выдаётся — пользователь входит обычным способом (не создаём вход «по ссылке из письма»).
  - Неверный, истёкший, использованный, заменённый токен или неподходящий пользователь → одинаковый
    `400 password_reset_token_invalid`. Пароль, нарушающий политику ADR-013 §3, → `422` (`body.password`),
    ссылка остаётся действующей. `429`, `403 csrf_failed`.
- Оба маршрута при выключенной почте → `404 not_found` (как OIDC без настройки); при
  `PASSWORD_LOGIN_ENABLED=false` → `403 password_login_disabled` (как login и activate, ADR-026 §6) — до любой
  проверки.
- Странице входа нужно знать, показывать ли «Forgot password?»: в `GET /auth/oidc/config` (уже публичный «конфиг
  страницы входа») добавляется поле `password_reset_enabled` = почта настроена **и** вход по паролю включён. Новый
  публичный маршрут ради одного булева не вводим.
- `GET /system/settings` (администратор): `"smtp": { "configured": true, "host": "smtp.example.test", "port": 587,
  "security": "starttls", "sender": "kb@example.test", "auth": { "configured": true } }` — без пароля и имени
  пользователя (поле `sender`, а не `from`, — уточнено при реализации: `from` — ключевое слово Python). Публично раскрывается только `password_reset_enabled`.

### 4. Отправка письма — Celery

- API после проверки лимитов ставит задачу `plummy.auth.send_password_reset` в новую очередь `mail` (её слушает
  `worker` — сервис с egress и секретами; `worker-ingestion` без сети её не получает). Аргумент — канонический email;
  `argsrepr` задачи маскирован, наш код email не логирует.
- Worker: ищет пользователя; если подходящего нет (нет пользователя, `invited`, `disabled`, удалён, нет пароля —
  только SSO) — **письмо не отправляется**, пишется audit и задача завершается. Иначе — «cooldown»: если действующий
  токен выдан менее 60 с назад, повтор игнорируется (защита от дублей и mail-bombing); затем новый токен, хэш в БД,
  письмо, audit.
- Повторы: временные ошибки (соединение, таймаут, ответы SMTP `4xx`) — до 3 попыток с backoff; каждая попытка
  выпускает новый токен, прежний заменяется. Постоянные (`5xx`, отказ сетевой политики, ошибка TLS-проверки) — без
  повтора. В лог и audit — только класс ошибки и код SMTP, без текста ответа сервера, заголовков и адресов.
- Письмо — plain text на английском (как интерфейс), фиксированный шаблон: ссылка, срок действия, «если вы не
  запрашивали — проигнорируйте письмо». Пользовательские данные (display name) в заголовки не попадают; письмо
  собирается `email.message.EmailMessage` (защита от header injection). Без трекинга, внешних изображений и HTML.

### 5. Лимиты

- `reset-request`: профиль `login` (5/мин и 20/час на IP + email, 30/мин на IP) **плюс** не более 3 запросов в час на
  email (SHA-256 email, как ключ `login`) — чтобы нельзя было засыпать чужой ящик письмами. Redis недоступен — `503`
  (fail closed).
- `reset`: профиль `activation` (10/мин на IP) — подбор 256-битного токена невозможен, лимит ограничивает нагрузку
  (хэширование пароля).

### 6. Audit

- `auth.password.reset_requested` — пишет worker: `outcome = success` (письмо отправлено, `target` = пользователь) или
  `denied` с `reason` (`unknown_email`, `not_eligible`, `cooldown`), или `failure` (`reason = smtp_error` + код).
  Email открытым текстом не пишется; для неизвестного адреса — без `target`.
- `auth.password.reset` — `success` (`target` = пользователь, `sessions_revoked`) или `denied` с причиной
  (`unknown_token`, `expired`, `not_eligible`, `password_changed`), по аналогии с `user.activation.rejected`.
- Токен, ссылка, пароль, SMTP-пароль и ответы SMTP-сервера не попадают в audit и логи.

### 7. Frontend

- `/login`: ссылка «Forgot password?» при `password_reset_enabled`.
- `/forgot-password`: поле email; после отправки — всегда одно и то же сообщение «If an account exists for this
  address, we sent a link. It is valid for 30 minutes.».
- `/reset-password`: токен из `#token=…` читается один раз и сразу убирается из адресной строки
  (`history.replaceState`); новый пароль с подтверждением и подсказкой политики; успех — переход на `/login` с
  сообщением; `400` — «ссылка недействительна или истекла» и ссылка на `/forgot-password`.

### 8. Dev и E2E

- `deploy/e2e/fake_smtp.py` (stdlib, по аналогии с `fake_oidc.py`): SMTP-сервер со STARTTLS и `AUTH PLAIN` и HTTP
  endpoint со списком полученных писем для теста. Сертификат и тестовый CA генерируются при старте в общий volume,
  backend/worker получают CA через `SMTP_CA_FILE`; в `deploy/e2e/plummy.toml` — запись allowlist
  `smtp://fake-smtp:2525`, `purposes = ["mail"]`. Проверка сертификата не отключается.
- Тот же фейк — профиль для dev-стека (почта по умолчанию выключена).

## Alternatives

| Вариант | Почему отклонён |
|---|---|
| Оставить только CLI и администратора | Не решает задачу: пользователь зависит от администратора, администратор — от доступа к серверу |
| `aiosmtplib` / `aiosmtpd` | Новые зависимости; синхронный `smtplib` в Celery-задаче достаточен, фейк-сервер пишется на stdlib |
| HTTP API почтовых сервисов (SendGrid, SES API) через `SafeHttpClient` | Привязка к поставщику; SMTP relay есть в любой организации, в том числе внутренний |
| Разрешить SMTP без TLS (порт 25 во внутренней сети) | Ссылка сброса — учётные данные; перехват письма в сети = захват учётной записи |
| Токен генерирует API, worker только отправляет | Токен оказался бы в сообщении брокера (Redis) и в аргументах задачи; время ответа API зависело бы от существования пользователя |
| После сброса сразу выдавать сессию (как активация) | Удобнее на один шаг, но превращает ссылку из письма в вход; отдельный вход оставляет место будущему MFA |
| `404`/иной ответ для неизвестного email | Перечисление пользователей |
| Отдельный публичный `GET /auth/password/reset/config` | Лишний маршрут; поле в `GET /auth/oidc/config` (публичная конфигурация страницы входа) достаточно |

## Consequences

- Миграция `0019`: таблица `password_reset_tokens`, причина отзыва сессии `password_reset`; права runtime-роли
  (`db grant-runtime`).
- Новые Instance Settings `SMTP_*`, очередь `mail` у `worker` (dev и prod compose), CLI `mail check`.
- Новые публичные маршруты, поле `password_reset_enabled`, раздел `smtp` в `GET /system/settings` — minor 1.x:
  snapshot OpenAPI, API_CONTRACTS (снимается «Вне 1.0»), `tests/route_inventory.py`.
- Почтовый порт впоследствии может отправлять ссылки активации (ADR-015) — это отдельное решение, здесь не
  реализуется.
- Почта — новая зависимость доступности восстановления, но не входа: неработающий SMTP не влияет на `ready` и логин;
  CLI `admin reset-password` остаётся.

## Security considerations

- Захват учётной записи через ссылку = доступ к почтовому ящику пользователя; это принятый в отрасли компромисс.
  Ограничения: TTL 30 мин, одноразовость, замена прежнего токена, инвалидация при смене пароля, отзыв всех сессий
  после сброса, audit, письмо уведомляет владельца ящика о запросе.
- Перечисление пользователей: одинаковый `202` без тела, проверка пользователя в worker (нет timing-канала в API),
  одинаковый `400` для всех причин отказа токена.
- Mail-bombing и злоупотребление очередью: лимиты на IP и на email, cooldown 60 с на пользователя.
- SSRF: SMTP-хост задаётся только на сервере, тем не менее соединение проходит политику ADR-007 с DNS pinning;
  внутренний relay — только явной записью allowlist.
- Перехват в пути: обязательный TLS с проверкой сертификата, отказ при отсутствии `STARTTLS`.
- Утечки: токен не покидает worker кроме письма; в БД — SHA-256; SMTP-пароль — файлом, `SecretStr`, не логируется,
  не возвращается API; тексты ответов SMTP-сервера не логируются.
- Администратор: сброс по почте работает и для администраторов (единственного тоже) — это и есть цель. Для
  инсталляций, где это нежелательно, почта просто не настраивается; CLI остаётся последним средством.

## Implementation notes

`domain/audit.py` (события), `application/auth/password_reset.py` (request/send/reset use cases),
`application/ports` (`MailSender`, репозиторий токенов, постановка задачи), `infrastructure/mail/smtp.py`,
`infrastructure/db` (`SqlPasswordResetTokenRepository`), `core/network` (`EgressPurpose.MAIL`, схемы `smtp`/`smtps`),
`workers/tasks/mail.py`, `api/v1/auth` (маршруты), frontend `features/auth`.

## Related documents

[ADR-006](0006-initial-setup-and-system-configuration.md) · [ADR-007](0007-network-access-and-local-llm.md) ·
[ADR-013](0013-auth-session-strategy.md) · [ADR-015](0015-user-activation-links.md) ·
[ADR-026](0026-oidc-single-sign-on.md) · [SECURITY_MODEL.md §4](../SECURITY_MODEL.md) ·
[API_CONTRACTS.md §2.2, §5](../API_CONTRACTS.md) · [DEPLOYMENT.md §3](../DEPLOYMENT.md)

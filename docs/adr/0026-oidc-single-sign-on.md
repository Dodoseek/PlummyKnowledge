# ADR-026: OIDC Single Sign-On

- **Status:** Accepted
- **Date:** 2026-11-30 (утверждено владельцем проекта вместе с планом Фазы 14)
- **Amends:** [ADR-013](0013-auth-session-strategy.md) (способы входа; сессии и CSRF не меняются)

## Context

Вход — только локальный, по паролю ([ADR-013](0013-auth-session-strategy.md)); пользователей создаёт
администратор ссылкой активации ([ADR-015](0015-user-activation-links.md)). Blueprint (§5), PRODUCT_SPEC (§9) и
SECURITY_MODEL (§4) называют OIDC следующей фазой после MVP; SAML и SCIM — позднее. Организации хотят входить
корпоративной учётной записью: увольнение и блокировка в IdP, MFA и политика паролей — на стороне IdP, без
второго пароля в PlummyKnowledge.

Ограничения, которые решение обязано сохранить:

- одна инсталляция — одна организация ([ADR-012](0012-single-organization-deployment.md)): нет «входа через
  любой Google», нет multi-tenant authority;
- Instance Settings меняются только на сервере ([ADR-006](0006-initial-setup-and-system-configuration.md)):
  настройка IdP и client secret — не через API;
- все исходящие соединения — через `SafeHttpClient` и allowlist ([ADR-007](0007-network-access-and-local-llm.md)):
  IdP бывает внутренним (Keycloak, Authentik в сети организации);
- сессии, cookie и CSRF — ADR-013 без изменений: OIDC меняет только способ установить личность;
- права, роли и доступ к KB — только в PlummyKnowledge; frontend не является security boundary.

## Decision

### 1. Один провайдер OpenID Connect на инсталляцию

- Поддерживается **любой** провайдер OpenID Connect 1.0 с discovery (Keycloak, Microsoft Entra ID одного tenant,
  Google Workspace, Okta, Authentik и т. п.); провайдер-специфичного кода нет.
- Ровно один провайдер на инсталляцию. Несколько IdP — отдельное решение при реальной потребности.
- Instance Settings (окружение, секрет — файлом):

  | Переменная | Назначение |
  |---|---|
  | `OIDC_ISSUER` | Issuer провайдера, HTTPS (кроме `APP_ENV != production`); без него OIDC выключен |
  | `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` | Confidential client; секрет только из файла, в БД и API не попадает |
  | `OIDC_DISPLAY_NAME` | Подпись кнопки входа («Sign in with …»), по умолчанию `SSO` |
  | `OIDC_SCOPES` | По умолчанию `openid email profile`; `openid` обязателен |
  | `OIDC_PROVISIONING` | `link_only` (по умолчанию) или `auto` (§4) |
  | `OIDC_ALLOWED_EMAIL_DOMAINS` | Список доменов; обязателен при `auto` и ограничивает связывание по email (§4) |
  | `PASSWORD_LOGIN_ENABLED` | `true` (по умолчанию); `false` отключает вход по паролю (§6) |

- Discovery (`{issuer}/.well-known/openid-configuration`) читается при первом входе и кэшируется в процессе на
  час; после ошибки повтор — не чаще раза в 30 с, а уже полученный документ продолжает использоваться (уточнено в
  шаге 14.2: при сбое IdP вход не блокируется на минуты). `issuer` документа должен **точно** совпасть с
  `OIDC_ISSUER`; endpoints `authorization_endpoint`, `token_endpoint`, `jwks_uri` должны быть HTTPS-адресами
  (`http` — только вне production); IdP без PKCE S256 или без `code` flow отклоняется. Недоступный IdP не делает
  API неготовым (вход по паролю продолжает работать); неверная конфигурация — понятная ошибка входа и проверка
  `plummy.cli`, а не молчаливый откат на пароль.
- Новое назначение соединений `EgressPurpose.IDENTITY` и тип `oidc` записи allowlist: внешний IdP проходит обычные
  проверки ADR-007, внутренний — только по записи в `CONFIG_FILE` с `purposes = ["identity"]`.

### 2. Поток: Authorization Code + PKCE, state, nonce

- `GET /api/v1/auth/oidc/start` (публичный): сервер создаёт `state` (256 бит), `nonce` (256 бит) и PKCE
  `code_verifier` (S256); запись `{nonce, code_verifier, return_path, binding_hash, created_at}` хранится в Redis под
  SHA-256(`state`) с TTL 10 минут. Ответ — `302` на `authorization_endpoint` с `response_type=code`,
  `redirect_uri = PUBLIC_URL/api/v1/auth/oidc/callback`, `scope`, `state`, `nonce`, `code_challenge`.
- **Привязка к браузеру:** вместе с редиректом ставится cookie `__Host-pk_oidc` (dev — `pk_oidc`;
  `HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=600`) со случайным значением; в записи `state` хранится его
  SHA-256. Callback без этой cookie или с другой — отказ. Это закрывает login CSRF (подстановку чужого кода в
  браузер жертвы), которую одноразовый `state` сам по себе не закрывает.
- `return_path` — только относительный путь приложения из фиксированного списка (по умолчанию `/`); open redirect
  невозможен.
- `GET /api/v1/auth/oidc/callback`: `state` забирается атомарно (`GETDEL`), cookie привязки сверяется и удаляется,
  `code` обменивается на токены у `token_endpoint` (`client_secret_basic`, `code_verifier`) через `SafeHttpClient`.
  Успех — новая сессия ADR-013 (как после `POST /auth/login`, с отзывом существующей сессии из cookie как
  `superseded`) и `302` на `return_path`. Любой отказ — `302` на `/login?error=<код>` с фиксированными кодами
  `oidc_failed`, `oidc_denied`, `oidc_not_linked`, `oidc_email_unverified`, `oidc_user_disabled`; описание ошибки
  от IdP не показывается и не логируется целиком (только `error` из ограниченного списка RFC 6749).
- Access token и refresh token провайдера **не сохраняются**: после проверки ID token они отбрасываются.
  `userinfo` не запрашивается — нужные claims берутся из ID token.

### 3. Проверка ID token

- Подпись JWS проверяется ключом из `jwks_uri` по `kid`; алгоритмы — только `RS256`, `PS256`, `ES256` (разрешённые
  явно; `none` и `HS*` отклоняются всегда, ключ не выбирается по `alg` из токена). Неизвестный `kid` — одно
  обновление JWKS (не чаще раза в минуту), затем отказ.
- Claims: `iss` = `OIDC_ISSUER` точно; `aud` содержит `OIDC_CLIENT_ID`, при нескольких `aud` — `azp` =
  `OIDC_CLIENT_ID`; `exp`, `iat`, `nbf` с допуском 60 с; `nonce` = сохранённому (сравнение constant-time);
  `sub` — непустой, ≤ 255 символов.
- Библиотека — `PyJWT` (поверх уже используемого `cryptography`), с явным списком алгоритмов и обязательными
  claims. Свою реализацию JWS не пишем: ошибки проверки подписи — классический источник обхода аутентификации.

### 4. Связь с пользователем PlummyKnowledge

- Внешняя личность — пара (`iss`, `sub`) в новой таблице `user_identities` (одна личность — один пользователь,
  `UNIQUE (issuer, subject)`; у пользователя не больше одной личности этого issuer). После связывания вход
  сопоставляется **только** по (`iss`, `sub`): смена email в IdP не перепривязывает учётную запись и не даёт войти
  в чужую.
- **Первый вход** (личности ещё нет) требует `email_verified = true` и email, домен которого входит в
  `OIDC_ALLOWED_EMAIL_DOMAINS` (если список задан); иначе `oidc_email_unverified` / `oidc_not_linked`.
  - `link_only` (по умолчанию): пользователь с этим email уже создан администратором (`invited` или `active`).
    Личность связывается; `invited` становится `active` без пароля, ссылка активации аннулируется. Нет
    пользователя — `oidc_not_linked`: администратор создаёт его в Users, как сейчас.
  - `auto`: нет пользователя — он создаётся (`active`, без пароля, `display_name` из `name`, иначе из email) с
    ролью `member` без доступа к KB; права выдаёт администратор. `OIDC_ALLOWED_EMAIL_DOMAINS` обязателен.
- Связывание по email с **существующим** `active` пользователем, у которого есть пароль, разрешено только на
  первом входе и при условиях выше; в audit пишется `user.identity.linked`. Риск захвата учётной записи через IdP,
  выдающий непроверенные email, закрывается требованием `email_verified` и списком доменов; поэтому
  multi-tenant authority (Entra `common`/`organizations`, issuer, общий для внешних организаций) не поддерживаются
  — issuer должен принадлежать организации.
- `disabled` и удалённый пользователь не входят и через OIDC (`oidc_user_disabled`); блокировка в IdP действует со
  следующего входа, уже выданные сессии живут по срокам ADR-013 — администратор отключает пользователя и в
  PlummyKnowledge (это отзывает его сессии сразу).
- Администратор видит связанные личности пользователя и может отвязать личность (`DELETE
  /users/{id}/identities/{identity_id}`, `users.manage`, audit `user.identity.unlinked`, сессии пользователя,
  созданные через OIDC, отзываются).
- Группы и роли из claims IdP **не** импортируются в этой фазе: роли и доступ к KB по-прежнему назначает
  администратор. Сопоставление групп IdP — отдельное решение.

### 5. Сессии

- Сессия — ADR-013 без изменений (cookie, CSRF, сроки, проверка на каждом запросе). Новая колонка
  `sessions.auth_method` (`password` | `oidc`) — для audit, списка сессий и отзыва при отвязке личности.
- Выход — локальный (как сейчас). RP-initiated logout и back-channel logout IdP — вне этой фазы.
- Пользователь без пароля не может сменить пароль (`409 password_not_set`); смена пароля пользователя с паролем и
  личностью не трогает OIDC-сессии сверх правил ADR-013 (`password_changed_at` отзывает все сессии, как сейчас).

### 6. Вход по паролю

- `PASSWORD_LOGIN_ENABLED=true` (по умолчанию): оба способа входа.
- `false`: `POST /auth/login` → `403 password_login_disabled`, ссылки активации не выдаются (пользователи
  входят через IdP). Первоначальная настройка (ADR-006) по-прежнему создаёт администратора с паролем, а
  восстановление доступа при недоступном IdP — на сервере: владелец возвращает `PASSWORD_LOGIN_ENABLED=true` и
  перезапускает стек, `plummy.cli admin reset-password` работает как сейчас. Отдельного «аварийного» пароля в обход
  настройки нет.

### 7. Защита и наблюдаемость

- Лимиты: `oidc start` 30/мин и `oidc callback` 30/мин на IP; Redis недоступен — `503` (fail closed, как login).
- Audit: `auth.login.succeeded` и `auth.login.failed` с `method = oidc` и кодом причины; `user.identity.linked`,
  `user.identity.unlinked`, `user.created` с `source = oidc`. Не пишутся: `code`, токены, `state`, `nonce`, claims
  ID token кроме `iss`, `sub` (в audit — SHA-256 `sub`) и домена email.
- `GET /system/settings` сообщает `auth.oidc.enabled`, `display_name`, `redirect_uri`, `provisioning` и
  `password_login_enabled` (без client secret); `GET /auth/oidc/config` (публичный) отдаёт
  странице входа только `enabled`, `display_name` и `password_login_enabled`.
- Контракт: новые маршруты и поля — minor 1.x ([ADR-025](0025-semver-and-contract-stability.md)); snapshot OpenAPI,
  API_CONTRACTS и `tests/route_inventory.py` обновляются в коммитах шагов.

## Alternatives

| Вариант | Почему отклонён |
|---|---|
| Провайдер-специфичные кнопки (Google, Microsoft) | Больше кода и конфигурации; общий OIDC покрывает их и self-hosted IdP |
| Несколько IdP сразу | Нет запроса; усложняет связывание и UI. Таблица `user_identities` позволит добавить позже |
| SAML 2.0 | Blueprint откладывает SAML; XML-подписи — тяжёлая и рискованная зависимость |
| Связывание только вручную (администратор вводит `sub`) | Неудобно; связывание по проверенному email и домену при первом входе даёт тот же контроль |
| Связывание по email на каждом входе | Смена или переиспользование email в IdP давали бы вход в чужую учётную запись |
| Сессия на основе токенов IdP (проверять access token на каждом запросе) | Противоречит ADR-013; зависимость каждого запроса от IdP; хранение токенов |
| Собственная проверка JWS на `cryptography` | Ошибки в разборе заголовка и выборе алгоритма — частая причина обхода; `PyJWT` — небольшая проверенная зависимость |
| `authlib` / OIDC SDK | Больше кода и HTTP-клиент мимо `SafeHttpClient` |
| Импорт групп IdP в роли | Сопоставление и его безопасность (кто управляет группами IdP) — отдельное решение |

## Consequences

- Новая таблица `user_identities` и колонка `sessions.auth_method` (миграция `0018`); новая зависимость `PyJWT`.
- Новые маршруты: `GET /auth/oidc/config`, `GET /auth/oidc/start`, `GET /auth/oidc/callback`,
  `GET /users/{id}/identities`, `DELETE /users/{id}/identities/{identity_id}`; новый код `password_login_disabled`,
  `password_not_set`.
- Новая страница входа с кнопкой IdP, раздел «Sign-in» в карточке пользователя и в `/account`.
- E2E с фейковым IdP (`deploy/e2e/fake_oidc.py`); руководство `docs/guides/sso.md` (Keycloak, Entra ID, Google
  Workspace).
- Выпуск — minor 1.1.0 (по решению владельца).

## Security considerations

- Login CSRF и подстановка кода — привязка `state` к cookie браузера; replay — одноразовый `state` и `nonce`;
  перехват кода — PKCE и confidential client.
- Подделка ID token — проверка подписи с allowlist алгоритмов, `iss`, `aud`/`azp`, сроков; JWKS только с
  `jwks_uri` проверенного issuer через `SafeHttpClient`.
- Захват учётной записи через email — `email_verified`, список доменов, связь по (`iss`, `sub`) после первого входа,
  запрет multi-tenant issuer.
- Отключённый в IdP пользователь сохраняет выданные сессии до истечения сроков ADR-013 — задокументированный
  компромисс; администратор отключает пользователя в PlummyKnowledge.
- IdP — новая граница доверия: его администратор может выдать любую личность своего домена. Это ожидаемо: IdP
  принадлежит организации ([ADR-012](0012-single-organization-deployment.md)); в threat model (SECURITY_MODEL §17)
  добавляется строка.
- Контрольные проверки шага: подделанная подпись, `alg=none`/`HS256` с публичным ключом, чужой `aud`, просроченный
  токен, неверный `nonce`, повтор `state`, callback без cookie привязки, `email_verified=false`, чужой домен,
  смена email в IdP, отключённый пользователь, вход по паролю при `PASSWORD_LOGIN_ENABLED=false`.

## Implementation notes

- `infrastructure/identity/oidc.py` — discovery, JWKS, обмен кода, проверка ID token (за портом
  `IdentityProvider` в `application/ports.py`); `application/auth/oidc.py` — start, callback, связывание и
  provisioning; маршруты — `api/v1/auth/oidc.py`.
- Код `state` в Redis и проверок redirect — общий с OAuth коннекторов (ADR-020), где он подходит.

## Related documents

[ADR-013](0013-auth-session-strategy.md) · [ADR-015](0015-user-activation-links.md) ·
[ADR-006](0006-initial-setup-and-system-configuration.md) · [ADR-007](0007-network-access-and-local-llm.md) ·
[ADR-012](0012-single-organization-deployment.md) · [ADR-025](0025-semver-and-contract-stability.md) ·
[SECURITY_MODEL.md §4](../SECURITY_MODEL.md) · [DATABASE_SCHEMA.md §3](../DATABASE_SCHEMA.md)

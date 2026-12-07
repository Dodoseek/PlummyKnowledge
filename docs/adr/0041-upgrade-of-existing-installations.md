# ADR-041: Upgrade of Existing Installations

- **Status:** Accepted (владелец проекта, 2026-12-07)
- **Date:** 2026-12-07

## Context

Обновление сейчас описано тремя строками ([DEPLOYMENT.md §9](../DEPLOYMENT.md)): backup → `git checkout` новой
версии → `docker compose up -d --build --wait` → ручная проверка; откат — `restore.sh` на чистую инсталляцию.
Чего не хватает:

- **Канал доставки.** Образы собираются только локально из исходников (`PLUMMY_IMAGE_PREFIX=plummy`,
  `PLUMMY_IMAGE_TAG=local`); `release.yml` создаёт только GitHub Release с заметками. Сборка `worker-ingestion`
  (Docling, модели OCR) — около 4 ГБ и десятки минут на сервере; тег `local` перезаписывается, поэтому прежние
  образы для отката не сохраняются.
- **Нет проверок до обновления.** Никто не мешает перепрыгнуть через major, откатиться на более старую версию
  кодом (миграции вниз не поддерживаются, ADR-023 §6) или запустить новую версию с конфигурацией, которой не хватает
  нового секрета.
- **Backup и откат — ручные.** `restore.sh` требует пустых volumes и файла удалений, которого при откате неудачного
  обновления нет.
- **CI** проверяет upgrade path только по схеме БД `v0.5.0` (job «Production stack»), а не с последнего релиза
  (`v1.1.0`) и не с данными, созданными прежней версией.
- **Администратор не узнаёт о новых релизах**, кроме как следя за GitHub вручную.

Ограничения: [ADR-007](0007-network-access-and-local-llm.md) (исходящие запросы только через `SafeHttpClient`,
air-gapped установки), [ADR-025](0025-semver-and-contract-stability.md) §4 (внутри 1.x обновление без ручных
шагов, downgrade не поддерживается), [ADR-024](0024-database-owner-and-runtime-roles.md)/[ADR-033](0033-ingestion-database-role-and-redis-user.md)
(права ролей выдаёт `migrate`), [ADR-023](0023-production-deployment.md) §6 (формат backup), отсутствие телеметрии.

## Decision

### 1. Поддерживаемый сценарий

Поддерживается **один** сценарий: стек `compose.prod.yaml` на одном хосте, развёрнутый из git-клона репозитория
(ADR-023). Он одинаков для своего сервера, VM в облаке и локальной машины с production-стеком. Dev-стек
(`compose.yaml`) обновляется как checkout (`git pull` + `docker compose up --build`) — без backup и отката.
Kubernetes, managed-контейнеры и внешние оркестраторы — вне MVP; внешний PostgreSQL/S3 через override-файл
поддерживается скриптом, если override указан в `COMPOSE_FILE` (откат с внешней БД — §4, ограничение).

### 2. Канал доставки — готовые образы в GHCR и сборка из тега

- `release.yml` по тегу `vX.Y.Z` собирает и публикует образы `ghcr.io/dodoseek/plummyknowledge/{backend,
  worker-ingestion,web,postgres,redis,versitygw}` с тегами `X.Y.Z` и `X.Y` (без `latest`), платформа
  `linux/amd64`. Каждый образ подписан **cosign keyless** (OIDC GitHub Actions, Sigstore) и снабжён **SLSA
  build provenance** (`actions/attest-build-provenance`). Образы подписываются по digest.
- `upgrade.sh` по умолчанию тянет образы из GHCR (`PLUMMY_IMAGE_SOURCE=registry`) и, если на хосте есть `cosign`,
  проверяет подпись (`--certificate-identity` = workflow `release.yml` этого репозитория на теге); без `cosign`
  печатает предупреждение и команду проверки. `PLUMMY_IMAGE_SOURCE=build` — сборка из тега git (air-gapped
  установки, свой `PLUMMY_SHOW_AUTHOR_LINK=false`, недоверие к registry).
- Образы всегда помечаются версией (`PLUMMY_IMAGE_TAG=X.Y.Z`), а не `local`: образы прежней версии остаются на
  хосте, откат не требует пересборки. Скрипт записывает `PLUMMY_IMAGE_TAG` и `PLUMMY_IMAGE_PREFIX` в
  `deploy/prod/.env` (копия прежнего файла — рядом с backup).

### 3. Команда обновления `deploy/scripts/upgrade.sh`

```bash
sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups   # интерактивно: заметки, подтверждение
sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups --yes
sudo sh deploy/scripts/upgrade.sh 1.2.0 --check                            # только preflight, ничего не меняет
```

Скрипт запускается от того же пользователя, что `init-secrets.sh` (root на сервере: файлы секретов принадлежат
сервисам); git выполняется от владельца checkout.

Шаги (каждый печатается; при ошибке до шага 5 инсталляция не изменена). Реализация отличается от первоначального
плана порядком: образы готовятся **до** окна обслуживания, пока прежняя версия обслуживает пользователей.

1. **Исходное состояние.** Версия работающего стека (`/VERSION` в `backend`, ревизия Alembic), рабочее дерево
   git без изменений отслеживаемых файлов, тег `vX.Y.Z` существует (`git fetch --tags`), место на диске для backup.
2. **Переход на код цели.** `git checkout vX.Y.Z` и повторный запуск `upgrade.sh` из новой версии (новая логика
   проверок всегда та, что выпущена вместе с целевой версией). Прежний ref запоминается для отката.
3. **Образы и секреты.** Pull (с проверкой подписи) или build образов цели; `init-secrets.sh` создаёт только
   секреты, которых ещё нет (существующие файлы не меняет), затем проверяется, что все файлы секретов читаются.
   **Preflight** (§5) в **целевых** образах с текущими `.env`, секретами и `CONFIG_FILE`:
   `docker compose config --quiet`, `upgrade check-path` и проверка конфигурации каждого сервиса.
4. **Заметки релизов.** `python -m plummy.cli upgrade notes --from <текущая> --to <цель> < CHANGELOG.md`: разделы
   всех версий между текущей и целевой; `Upgrade notes`, `Security`, `Deprecated`, `Removed` и `Changed` целиком,
   остальное — числом записей и ссылкой на заметки. Без `--yes` — подтверждение (`--check` останавливается здесь
   и возвращает прежний код).
5. **Окно обслуживания и backup.** Останавливаются `nginx`, `scheduler` и worker-сервисы (пользователи и фоновые
   задачи не меняют данные), затем `backup.sh` (БД + объекты, ADR-023 §6) и копия `.env`. Так как после начала
   дампа данные никто не меняет, откату файл удалений не нужен.
6. **Миграции.** `split-db-roles.sh` (идемпотентно, ADR-024/033), `docker compose run --rm migrate` (`alembic
   upgrade head`, `db grant-runtime`, запись установленной версии — §6).
7. **Запуск и проверка.** `docker compose up -d --wait` (healthcheck включает readiness), версия в `/VERSION`
   нового backend и `instance_state.installed_version` совпадают с целевой.
8. **Откат при ошибке на шагах 6–7** (автоматически, `--no-rollback` отключает): остановка стека,
   `git checkout` прежнего ref и прежний `.env`; если миграции уже применялись — удаляется **только** volume
   `postgres-data` (роли пересоздаёт initdb из тех же секретов), затем `restore.sh <backup> --no-deletions` с
   образами прежней версии. Итог печатается вместе с путём к backup и логам.

Прерывание (сигнал, закрытая SSH-сессия) после начала окна обслуживания тоже откатывает (trap); поэтому скрипт
советует запускать его в `tmux`/`screen`. Первое обновление с `1.1.0` (в нём ещё нет скрипта) — `git fetch --tags && git
checkout v1.2.0 && sh deploy/scripts/upgrade.sh 1.2.0 …`: скрипт видит, что код уже на целевом теге, и берёт
прежний ref из версии работающего стека (`v1.1.0`).

### 4. Версии и путь обновления

- Downgrade запрещён (целевая версия ниже установленной — отказ; откат — только restore, ADR-025 §4).
- Внутри major — с любой версии на любую более позднюю.
- Нижняя граница — `MIN_UPGRADE_FROM` (константа `plummy.domain.versions`, сейчас `0.5.0`: раньше нужен ручной
  шаг разделения ролей, ADR-024). Переход через major разрешён с предупреждением (`major upgrade: read the
  release notes`); выпуская 2.0.0, константу поднимают до последнего 1.x, если путь со старых версий не
  поддерживается. Отказ называет промежуточную версию.
- Dev-версии (`X.Y.Z-dev.N`) обновляются только с `--allow-dev` (CI и разработчики).
- Ограничение отката: с внешним PostgreSQL скрипт не удаляет volume, а останавливается с инструкцией
  (пересоздать БД средствами провайдера и выполнить `restore.sh`).

### 5. Preflight конфигурации

В целевых образах, не подключаясь к внешним сервисам и до остановки чего-либо:

- `python -m plummy.cli upgrade check-path --from <работающая версия> [--allow-dev]` — путь (§4); версия берётся
  из `/VERSION` работающего backend;
- проверка конфигурации каждого сервиса (`backend`, `worker`, `worker-mail`, `worker-ingestion`, `scheduler`,
  `migrate`) в его собственном окружении: загрузка Settings новой версии — новые обязательные переменные, файлы
  секретов, формат `CONFIG_FILE` и allowlist; ошибка выводится как есть и останавливает обновление.

Новые секреты создаёт идемпотентный `init-secrets.sh` (шаг 3). Предупреждения о deprecated-переменных и проверка
key ring против секретов в БД в первую версию не вошли: deprecated-переменных пока нет, а ключ проверяет
`secrets status` (DEPLOYMENT.md §4).

### 6. Установленная версия в БД

Миграция добавляет в `instance_state` поля `installed_version` и `installed_at`; `migrate` записывает их после
`alembic upgrade head`. Это источник истины для preflight, API уведомления (§7) и backup-манифеста; история
обновлений — событие аудита `system.upgraded` (`from`, `to`).

### 7. Уведомление о новой версии

- Instance Setting `UPDATE_CHECK_ENABLED` (`false` по умолчанию, ADR-006: меняется только конфигурацией). Пока
  выключено — **ни одного** исходящего запроса; air-gapped установки ничего не настраивают.
- Включено: задача Celery `plummy.maintenance.check_updates` в очереди `maintenance` (у `worker` есть сеть `egress`,
  у `scheduler` — нет) раз в 6 часов (Celery beat) запрашивает
  `https://api.github.com/repos/Dodoseek/PlummyKnowledge/releases?per_page=20` через `SafeHttpClient` с новым
  назначением `updates` (публичный адрес, allowlist не нужен; при прокси/фильтре — разрешить `api.github.com`).
  Запрос без cookies, токенов, идентификатора инсталляции и версии в `User-Agent` (`PlummyKnowledge`); ответ
  ограничен по размеру, берутся только поля `tag_name`, `draft`, `prerelease`, `published_at`; `body` и
  `html_url` не используются — ссылку на заметки строит backend из тега
  (`https://github.com/Dodoseek/PlummyKnowledge/releases/tag/vX.Y.Z`). Результат (последняя стабильная версия, время
  проверки, ошибка; при ошибке остаётся прежняя найденная версия) — в Redis (`plummy:updates:status`) с TTL 7 дней.
- API: `GET /api/v1/system/updates` (право `system.settings.read`): `current_version`, `check_enabled`,
  `checked_at`, `latest` (`version`, `published_at`, `release_url`), `update_available`, `major_upgrade`
  (следующий релиз — другой major), `last_error` (код, не текст ответа). Обычные пользователи версию цели не
  видят.
- UI: у администратора — точка-бейдж у пункта «Настройки» и баннер на страницах администрирования «Доступна
  версия X.Y.Z» со ссылкой на заметки и руководство по обновлению; скрыть баннер можно для конкретной версии
  (хранится в браузере). Если проверка выключена — на странице системы видна текущая версия и подсказка, как
  включить.

## Alternatives

- **Только сборка из тега.** Нет зависимости от registry, но 4 ГБ и десятки минут сборки на каждом сервере,
  невоспроизводимые образы, нет подписи. Оставлено как режим `build`.
- **Docker Hub или свой registry.** GHCR привязан к репозиторию, без отдельных учётных данных, поддерживает
  attestations; Docker Hub — лимиты pull для анонимных клиентов.
- **CLI внутри контейнера вместо shell-скрипта.** Контейнер не может останавливать соседние сервисы и делать
  `git checkout` без доступа к Docker socket — это недопустимо по ADR-023. Логика версий и конфигурации всё же в
  Python (`plummy.cli upgrade`), оркестрация — в `upgrade.sh`, как `backup.sh`/`restore.sh`.
- **Watchtower/автообновление.** Обновление без backup и окна обслуживания, без проверки пути — отклонено.
- **Проверка обновлений включена по умолчанию.** Удобнее, но это исходящий запрос, о котором администратор не
  просил, и косвенный сигнал «здесь работает PlummyKnowledge»; противоречит духу ADR-007 и обещанию «без
  телеметрии».
- **Откат через миграции вниз.** Не поддерживаются (ADR-023 §6), backup надёжнее.

## Consequences

- Администратор обновляется одной командой; простой — на время backup и миграций (минуты для типичной БД).
- Backup перед обновлением обязателен и занимает место; свободное место проверяет `backup.sh`.
- Релиз публикует образы: release workflow длиннее (сборка `worker-ingestion`), нужны права `packages: write`,
  `id-token: write`, `attestations: write`.
- CI получает job «Upgrade from the latest release» (§8) — ещё ~30–40 минут параллельно с остальными.
- Новое назначение egress `updates`, новая Instance Setting, новый маршрут и поля в `instance_state`.

## Security considerations

- Проверка обновлений — единственный исходящий запрос, не связанный с действием пользователя; выключена по
  умолчанию, идёт через `SafeHttpClient`, не передаёт данных об инсталляции; ответ GitHub — недоверенный ввод
  (строгий разбор SemVer, лимит размера, никакого HTML/Markdown из ответа в UI).
- Подпись и provenance образов; `upgrade.sh` проверяет подпись, если доступен `cosign`; режим `build` для тех, кто не
  доверяет registry.
- Backup остаётся без key ring и bootstrap token (ADR-023 §6); копия `.env` не содержит секретов (они — файлы).
- Скрипт не повышает привилегии: его запускает root (как `init-secrets.sh`), git выполняется от владельца checkout.
  `init-secrets.sh` и `split-db-roles.sh` он запускает сам — оба идемпотентны и не меняют существующих секретов.
- `PLUMMY_UPGRADE_FAULT=after-migrate` (только тесты) печатает предупреждение и ведёт к откату — не к потере данных.

## §8. Проверка в CI

Job «Upgrade from the latest release» в `ci.yml`: checkout последнего релиза (наибольший тег `vX.Y.Z`, сейчас
`v1.1.0`) → его `compose.prod.yaml` и образы → его `smoke.py run` создаёт данные (пользователь, KB, документы,
индекс) → сначала тест отката: `upgrade.sh --here --allow-dev` на текущий коммит в режиме `build` с
`PLUMMY_UPGRADE_FAULT=after-migrate` должен упасть, после отката работают прежние код и версия, `smoke.py
verify-upgrade` находит те же данные → затем настоящее обновление → `verify-upgrade` (вход, документы на месте,
поиск и ответ с цитатой) и `checks.sh` (роли БД) → повторный `--check` отказывает (версия уже установлена). Режим
`registry` и проверка подписи в CI не прогоняются: образы публикует только релиз. Job «Production stack» сохраняет проверку схемы `v0.5.0` (путь через 0.5.0, ADR-025 §4).

## Related documents

[ADR-006](0006-initial-setup-and-system-configuration.md) · [ADR-007](0007-network-access-and-local-llm.md) ·
[ADR-009](0009-automatic-versioning.md) · [ADR-023](0023-production-deployment.md) ·
[ADR-024](0024-database-owner-and-runtime-roles.md) · [ADR-025](0025-semver-and-contract-stability.md) ·
[DEPLOYMENT.md §9–§10](../DEPLOYMENT.md) · [SECURITY_MODEL.md](../SECURITY_MODEL.md)

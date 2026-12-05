# Infrastructure audit

Проверены `compose.yaml` (dev), `compose.prod.yaml`, `apps/backend/Dockerfile`, `apps/frontend/Dockerfile`,
`deploy/nginx/`, `deploy/prod/init-secrets.sh`, `.github/workflows/ci.yml`. Production-стек в этом аудите не
поднимался (CI-задача «Production smoke» делает это на каждом push).

## Внешняя доступность (production)

| Сервис | Опубликованные порты | Сети | Обоснование |
|---|---|---|---|
| nginx | 80, 443 на `PLUMMY_BIND_ADDRESS` (по умолчанию `0.0.0.0`) | public, app | Единственная точка входа; 80 — редирект и `/nginx-health` |
| backend | нет | app, data, egress | Только через Nginx; egress — провайдеры, OIDC |
| worker | нет | data, egress | Провайдеры и коннекторы |
| worker-mail | нет | data, egress | SMTP relay |
| worker-ingestion | нет | data | Без интернета: разбирает недоверенные файлы |
| scheduler | нет | data | — |
| postgres, redis, s3 | нет | data (`internal: true`) | Недоступны снаружи и без выхода в интернет |

Нет Flower, MinIO Console, debug-эндпоинтов; Swagger выключен в production по умолчанию. В dev backend
публикуется только на `127.0.0.1:8000`, PostgreSQL и Redis не публикуются.

## Контейнеры

| Требование | Состояние |
|---|---|
| Non-root | backend, workers, scheduler — `USER app`; nginx — непривилегированный (8080/8443) |
| `read_only`, `no-new-privileges`, `cap_drop: [ALL]` | Якорь `x-hardening` для nginx и сервисов приложения; redis и s3 — `read_only` + `no-new-privileges` |
| Лимиты CPU/памяти/pids | Есть у всех сервисов, переопределяются переменными |
| `privileged`, `network_mode: host`, docker.sock | Не используются (`network_mode: service:s3` только у `s3-init` для admin API на loopback) |
| Секреты | Файлы `/run/secrets/*` (0444 в каталоге 0700), не переменные окружения; не попадают в образы |
| Образы | Pinned теги, сборки redis/versitygw с обновлениями Alpine, Trivy в CI с исключениями в `deploy/trivy/` |

## Находки

### INFRA-01 = SEC-06 — egress только на уровне приложения (P3)

**Статус:** правила `DOCKER-USER` для сети `egress` описаны в DEPLOYMENT.md §7.2; применяет администратор хоста.

Сеть `egress` у backend, worker и worker-mail — обычная bridge-сеть. Рекомендуемая политика на хосте:

| Направление | Разрешить |
|---|---|
| Вход | 443/tcp (и 80/tcp для редиректа) на nginx; SSH — только с административных адресов |
| Выход backend/worker | 443/tcp к адресам провайдеров и коннекторов из allowlist; DNS к резолверу хоста |
| Выход worker-mail | 587 или 465/tcp к relay |
| Выход worker-ingestion, scheduler, postgres, redis, s3 | Запрещён (уже обеспечено `internal: true`) |
| Внутренние направления | Из `egress` в подсети хоста и облачные metadata (169.254.169.254) — запрещены |

### INFRA-02 — Redis без `maxmemory` (P3)

**Статус:** исправлено — `--maxmemory ${REDIS_MAXMEMORY:-384mb} --maxmemory-policy noeviction` аргументами
`redis-server` (формат `redis_conf` не меняется).

`init-secrets.sh` пишет в `redis_conf` `requirepass`, `appendonly`, `save`, `protected-mode`, но не
`maxmemory`. При росте (очереди Celery при массовой синхронизации, ключи лимитов) Redis упирается в cgroup
`mem_limit` (512m) и убивается OOM killer'ом, а не отвечает ошибкой записи. Так как лимиты работают fail
closed, падение Redis — это отказ входа и чата для всех (503) до перезапуска.
**Рекомендация:** `maxmemory` ≈ 75% от `REDIS_MEMORY_LIMIT` и `maxmemory-policy noeviction` (данные брокера
нельзя вытеснять); алерт на `used_memory`. Изменение формата `redis_conf` — публичный контракт
`deploy/scripts` (ADR-025), поэтому не внесено без решения владельца.

### INFRA-03 — нет ограничения соединений на Nginx (P4)

**Статус:** исправлено — `limit_conn` по адресу клиента, `PLUMMY_CONN_PER_IP` (100), `429`.

Лимиты запросов — в приложении (Redis, по IP и пользователю). `limit_conn`/`limit_req` в Nginx нет; таймауты
тела и keepalive заданы. **Рекомендация:** `limit_conn` по `$binary_remote_addr` (например, 50) как первая
линия против исчерпания воркеров API соединениями SSE.

### INFRA-04 — `worker-ingestion` и общие учётные данные (P2) — см. SEC-02

**Статус:** исправлено (ADR-033): у `worker-ingestion` только `ingestion_database_url` и `ingestion_redis_url`.

### INFRA-05 — `PLUMMY_BIND_ADDRESS` по умолчанию `0.0.0.0` (P4)

**Статус:** описано в DEPLOYMENT.md §8.

Ожидаемо для публичного сервиса; для внутрикорпоративной установки за VPN стоит указать в DEPLOYMENT.md
привязку к внутреннему интерфейсу.

## CI/CD

| Проверка | Состояние |
|---|---|
| Actions закреплены по SHA | Да |
| `permissions` на уровне workflow | Да (`contents: read` и точечно) |
| `pull_request_target` | Не используется: код из PR не получает секретов |
| `persist-credentials: false` | Да |
| Secret scan, ruff, mypy, ESLint, Prettier, тесты, E2E, pip-audit, npm audit, dependency review, Trivy | Да |
| Restore drill и upgrade path с `v0.4.0` | Да |

Рекомендация: Bandit/Semgrep в CI не нужны как блокирующие — правила ruff `S` уже включены (видно по `noqa:
S608`); Bandit в этом аудите нашёл только уже размеченные места.

## PostgreSQL, backup

- Владелец схемы и runtime-роль разделены (ADR-024), `audit_logs` — append-only для runtime-роли.
- Backup/restore: `deploy/scripts/backup.sh`, `restore.sh`, повторное применение удалений; restore drill
  выполняется в CI. В этом аудите restore не запускался.
- RPO определяется частотой запуска `backup.sh` (таймер хоста — решение администратора); RTO — время
  `restore.sh` + переиндексации не требуется (векторы в дампе).

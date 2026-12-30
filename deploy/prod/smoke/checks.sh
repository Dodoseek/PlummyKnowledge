#!/bin/sh
# Checks of the running production stack that the HTTP smoke test cannot see (CI job "Production stack").
# Uses the COMPOSE_* environment of the caller. Prints no secret values. Secret files owned by the services'
# users (init-secrets.sh run as root) are read with `sudo -n cat`.
set -eu
cd "$(dirname -- "$0")/../../.."
SECRETS=deploy/prod/secrets
status=0

echo "- only nginx publishes ports"
published=$(docker compose ps --format '{{.Service}} {{.Ports}}' | grep -- '->' | awk '{print $1}' | sort -u)
if [ "$published" != "nginx" ]; then
  echo "FAILED: services with published ports: $(echo "$published" | tr '\n' ' ')" >&2
  status=1
fi

echo "- secret values are not in the container configuration (docker inspect)"
inspect=$(docker inspect $(docker compose ps -aq))
for file in "$SECRETS"/*; do
  if [ -r "$file" ]; then value=$(cat "$file"); else value=$(sudo -n cat "$file"); fi
  case "$(basename "$file")" in
    redis_conf) continue ;;  # its password is checked as redis_password
  esac
  if printf '%s' "$inspect" | grep -qF -- "$value"; then
    echo "FAILED: the value of $(basename "$file") is visible in docker inspect" >&2
    status=1
  fi
done

echo "- the key ring is not readable by other users"
if docker compose logs --no-color backend worker 2>&1 | grep -q "key ring is accessible to other users"; then
  echo "FAILED: the key ring file is readable by other users" >&2
  status=1
fi

echo "- application filesystems are read-only"
# embedding-service (ADR-043) is optional: checked when its profile is on.
embedding=$(docker compose ps --services | grep -x embedding-service || true)
for service in nginx backend worker worker-mail worker-ingestion scheduler $embedding; do
  if [ "$(docker inspect -f '{{.HostConfig.ReadonlyRootfs}}' "$(docker compose ps -q "$service")")" != "true" ]; then
    echo "FAILED: $service has a writable root filesystem" >&2
    status=1
  fi
done

echo "- the ingestion worker, the scheduler and embedding-service have no internet access (internal networks only)"
for service in worker-ingestion scheduler postgres redis $embedding; do
  networks=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' \
    "$(docker compose ps -q "$service")")
  for network in $networks; do
    if [ "$(docker network inspect -f '{{.Internal}}' "$network")" != "true" ]; then
      echo "FAILED: $service is attached to the non-internal network $network" >&2
      status=1
    fi
  done
done

if [ -n "$embedding" ]; then
  echo "- embedding-service has no secrets, reaches neither the database nor Redis and cannot change the model files"
  container=$(docker compose ps -q embedding-service)
  if docker inspect -f '{{range .Mounts}}{{.Destination}} {{end}}' "$container" | grep -q /run/secrets; then
    echo "FAILED: embedding-service has secrets" >&2
    status=1
  fi
  networks=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' "$container")
  if [ "$(echo "$networks" | wc -w | tr -d ' ')" != 1 ]; then
    echo "FAILED: embedding-service is attached to several networks: $networks" >&2
    status=1
  fi
  if docker compose exec -T embedding-service sh -c ': > /var/lib/plummy/models/probe' 2>/dev/null; then
    echo "FAILED: embedding-service can write to the model volume" >&2
    status=1
  fi
fi

echo "- the services connect as the runtime role; only migrate has the schema owner's credentials (ADR-024)"
for container in $(docker compose ps -aq); do
  service=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$container")
  [ "$service" = migrate ] && continue
  if docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' "$container" | grep -q migration_database_url; then
    echo "FAILED: $service has the schema owner's database URL" >&2
    status=1
  fi
done
psql_su() { docker compose exec -T postgres psql -X -U postgres -d "${PLUMMY_DB_NAME:-plummy}" -Atc "$1"; }
runtime=${PLUMMY_DB_RUNTIME_USER:-plummy_app}
ingestion=${PLUMMY_DB_INGESTION_USER:-plummy_ingest}
users=$(psql_su "SELECT DISTINCT usename FROM pg_stat_activity
  WHERE datname = current_database() AND application_name LIKE 'plummy-%'
  AND application_name NOT LIKE 'plummy-worker-ingestion%' AND application_name NOT LIKE 'plummy-ingestion-%'
  ORDER BY 1")
if [ "$users" != "$runtime" ]; then
  echo "FAILED: service connections use the roles: $(echo "$users" | tr '\n' ' ')" >&2
  status=1
fi

echo "- worker-ingestion has only its own database role and Redis user (ADR-033)"
mounts=$(docker inspect -f '{{range .Mounts}}{{.Destination}} {{end}}' "$(docker compose ps -q worker-ingestion)")
for secret in database_url redis_url migration_database_url keyring.json secret_key; do
  case " $mounts " in
    *" /run/secrets/$secret "*) echo "FAILED: worker-ingestion has the secret $secret" >&2; status=1 ;;
  esac
done
users=$(psql_su "SELECT DISTINCT usename FROM pg_stat_activity
  WHERE datname = current_database() AND (application_name LIKE 'plummy-worker-ingestion%'
  OR application_name LIKE 'plummy-ingestion-%') ORDER BY 1")
if [ -n "$users" ] && [ "$users" != "$ingestion" ]; then
  echo "FAILED: worker-ingestion connects with the roles: $(echo "$users" | tr '\n' ' ')" >&2
  status=1
fi
grants=$(psql_su "SELECT has_table_privilege('$ingestion', 'users', 'SELECT')
  OR has_table_privilege('$ingestion', 'knowledge_base_access', 'INSERT')
  OR has_table_privilege('$ingestion', 'document_chunks', 'SELECT')
  OR has_table_privilege('$ingestion', 'sessions', 'SELECT')")
if [ "$grants" != "f" ]; then
  echo "FAILED: the ingestion role can read accounts or chunks, or grant access" >&2
  status=1
fi
denied=$(docker compose exec -T worker-ingestion python -c '
import os, redis
r = redis.Redis.from_url(open(os.environ["REDIS_URL_FILE"]).read().strip())
try:
    r.get("plummy:rl:smoke")
except redis.exceptions.NoPermissionError:
    print("denied")
')
if [ "$denied" != denied ]; then
  echo "FAILED: the Redis user of worker-ingestion can read keys outside the Celery namespace" >&2
  status=1
fi
audit=$(psql_su "SELECT has_table_privilege('$runtime', 'audit_logs', 'UPDATE')
  OR has_table_privilege('$runtime', 'audit_logs', 'DELETE') OR has_table_privilege('$runtime', 'audit_logs', 'TRUNCATE')
  OR has_database_privilege('$runtime', current_database(), 'CREATE')")
if [ "$audit" != "f" ]; then
  echo "FAILED: the runtime role can change the audit log or create schemas" >&2
  status=1
fi

[ "$status" -eq 0 ] && echo "production stack checks passed"
exit "$status"

#!/bin/sh
# One-time step of the database administrator when an installation created before 0.5.0 is upgraded
# (ADR-024 §5, DEPLOYMENT.md §6.1): creates the runtime role of the services next to the schema owner, and
# the ingestion role of the document parser (ADR-033) when an installation created before it is upgraded.
#
#   sh deploy/prod/init-secrets.sh            # adds the role passwords and the new database URLs
#   sh deploy/scripts/split-db-roles.sh
#   docker compose -f compose.prod.yaml --env-file deploy/prod/.env up -d   # migrate grants the privileges
#
# Connects to the postgres container as its bootstrap superuser through the local socket. Safe to repeat: an
# existing role keeps its password (only its attributes are reset to the safe ones). The password is read from
# the secret file and sent to psql on stdin, never as an argument. For an external or managed PostgreSQL run the
# equivalent SQL of DEPLOYMENT.md §6.1 instead.
# Uses compose.prod.yaml and deploy/prod/.env unless COMPOSE_FILE / COMPOSE_ENV_FILES are set.
set -eu

cd "$(dirname -- "$0")/../.."
: "${COMPOSE_FILE:=compose.prod.yaml}"
: "${COMPOSE_ENV_FILES:=deploy/prod/.env}"
export COMPOSE_FILE COMPOSE_ENV_FILES
DB_NAME=${PLUMMY_DB_NAME:-plummy}
SUPERUSER=${POSTGRES_SUPERUSER:-postgres}

case $DB_NAME in
  *[!a-z0-9_]* | [!a-z_]*) echo "PLUMMY_DB_NAME must be a lower-case database name" >&2; exit 1 ;;
esac

role_sql() { # role_sql <role> <password file>: psql input that creates the role once and resets its attributes
  case $1 in
    *[!a-z0-9_]* | [!a-z_]*) echo "database role '$1' must be a lower-case role name" >&2; exit 1 ;;
  esac
  [ -r "$2" ] || { echo "$2 is missing: run deploy/prod/init-secrets.sh first" >&2; exit 1; }
  password=$(cat "$2")
  # The password also goes into a database URL; init-secrets.sh generates URL-safe values only.
  case $password in
    '' | *[!A-Za-z0-9._~-]*) echo "$2 must contain a URL-safe password" >&2; exit 1 ;;
  esac
  printf '\\set role_name %s\n\\set app_db %s\n' "$1" "$DB_NAME"
  printf "\\\\set role_password '%s'\n" "$password"
  cat <<'SQL'
\connect postgres
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role_name') AS role_exists \gset
\if :role_exists
\echo role :role_name exists: password kept
\else
CREATE ROLE :"role_name" LOGIN PASSWORD :'role_password';
\echo role :role_name created
\endif
ALTER ROLE :"role_name" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
REVOKE ALL ON DATABASE :"app_db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"app_db" TO :"role_name";
SQL
}

# Check every input before anything touches the database.
runtime_sql=$(role_sql "${PLUMMY_DB_RUNTIME_USER:-plummy_app}" \
  "${PLUMMY_DB_RUNTIME_PASSWORD_FILE:-deploy/prod/secrets/db_runtime_password}")
ingestion_sql=$(role_sql "${PLUMMY_DB_INGESTION_USER:-plummy_ingest}" \
  "${PLUMMY_DB_INGESTION_PASSWORD_FILE:-deploy/prod/secrets/db_ingestion_password}")

docker compose up -d --wait postgres >/dev/null
{
  printf '%s\n%s\n' "$runtime_sql" "$ingestion_sql"
  printf '\\set app_db %s\n' "$DB_NAME"
  printf '%s\n' '\connect :"app_db"' 'REVOKE CREATE ON SCHEMA public FROM PUBLIC;'
} | docker compose exec -T postgres psql -X -q -v ON_ERROR_STOP=1 -U "$SUPERUSER" -d postgres
echo "Done. Start the stack: migrate grants both roles their privileges (db grant-runtime)."

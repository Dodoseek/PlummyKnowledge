#!/bin/sh
# Upgrade of a production installation (ADR-041, docs/guides/upgrade.md):
#
#   sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups          # notes, then a question
#   sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups --yes    # unattended
#   sudo sh deploy/scripts/upgrade.sh 1.2.0 --check                                   # preflight only
#
# Steps: the running version → the code of tag vX.Y.Z (this script then continues from the new code) → images
# of the new version (pulled and signature-checked, or built) while the old stack still serves → secrets added
# by the new version (init-secrets.sh keeps every existing file) → preflight in the new images: upgrade path
# and the configuration of every service → release notes → maintenance window: Nginx, workers and scheduler
# stop, backup.sh → database roles (split-db-roles.sh), migrations → the new stack → its version is checked.
# Any failure after the window opened rolls back: the previous code, .env and images; if the database was
# touched, its volume is dropped and the backup restored (nothing changed data after the dump: the users and
# the background tasks were stopped first, so no deletions file is needed).
#
# Run it as the user that ran init-secrets.sh (root on a server: the secret files belong to the services);
# git runs as the owner of the checkout. Run it in tmux or screen: an interrupted run rolls back too.
#
# Options:
#   --backup-dir DIR      where backup.sh writes the copy (required unless --check)
#   --yes                 do not ask before the maintenance window
#   --check               preflight and release notes only; the code goes back, nothing else changes
#   --no-rollback         leave a failed upgrade as it is (to investigate); prints the commands to roll back
#   --here                upgrade to the checked-out commit instead of a tag (development, CI)
#   --previous-ref REF    the code of the running version (default: tag v<running version>)
#   --allow-dev           accept development versions (X.Y.Z-dev.N) on either side
# Environment:
#   PLUMMY_IMAGE_SOURCE   registry (default: GHCR images of the release) or build (from the checked-out code)
#   PLUMMY_REGISTRY       image prefix of the registry (default ghcr.io/dodoseek/plummyknowledge)
#   PLUMMY_VERIFY_SIGNATURES  auto (default: with cosign when it is installed), require or skip
#   COMPOSE_FILE / COMPOSE_ENV_FILES / COMPOSE_PROFILES as for backup.sh (defaults: compose.prod.yaml and
#   deploy/prod/.env; set COMPOSE_PROFILES=s3 with the bundled S3 server). A running embedding-service (the
#   local embedding model, ADR-043) is upgraded too: its profile local-embeddings is added by itself.
#   PLUMMY_UPGRADE_FAULT=after-migrate  tests only: fail right after the migrations to exercise the rollback
set -eu

usage() {
  echo "usage: upgrade.sh (<version> | --here) [--backup-dir DIR] [--yes] [--check] [--no-rollback]" \
    "[--previous-ref REF] [--allow-dev]" >&2
  exit 2
}

TARGET="" HERE=no BACKUP_ROOT="" YES=no CHECK=no ROLLBACK=yes PREVIOUS_REF="" ALLOW_DEV=no
while [ $# -gt 0 ]; do
  case $1 in
    --backup-dir) [ $# -ge 2 ] || usage; BACKUP_ROOT=$2; shift ;;
    --previous-ref) [ $# -ge 2 ] || usage; PREVIOUS_REF=$2; shift ;;
    --yes) YES=yes ;;
    --check) CHECK=yes ;;
    --no-rollback) ROLLBACK=no ;;
    --here) HERE=yes ;;
    --allow-dev) ALLOW_DEV=yes ;;
    -*) usage ;;
    *) [ -z "$TARGET" ] || usage; TARGET=${1#v} ;;
  esac
  shift
done
{ [ -n "$TARGET" ] && [ "$HERE" = no ]; } || { [ -z "$TARGET" ] && [ "$HERE" = yes ]; } || usage
[ "$CHECK" = yes ] || [ -n "$BACKUP_ROOT" ] || { echo "--backup-dir is required" >&2; usage; }
case $TARGET in
  '' | [0-9]*.[0-9]*.[0-9]*) ;;
  *) echo "not a version: $TARGET" >&2; exit 2 ;;
esac
if [ -n "$BACKUP_ROOT" ]; then
  mkdir -p "$BACKUP_ROOT"
  BACKUP_ROOT=$(CDPATH= cd -- "$BACKUP_ROOT" && pwd)
fi

cd "$(dirname -- "$0")/../.."
: "${COMPOSE_FILE:=compose.prod.yaml}"
: "${COMPOSE_ENV_FILES:=deploy/prod/.env}"
export COMPOSE_FILE COMPOSE_ENV_FILES
SOURCE=${PLUMMY_IMAGE_SOURCE:-registry}
REGISTRY=${PLUMMY_REGISTRY:-ghcr.io/dodoseek/plummyknowledge}
VERIFY=${PLUMMY_VERIFY_SIGNATURES:-auto}
REPOSITORY_URL=https://github.com/Dodoseek/PlummyKnowledge
# The last env file wins when Compose reads several; the image tag is written there.
ENV_FILE=${COMPOSE_ENV_FILES##*,}
DB_USER=${PLUMMY_DB_USER:-plummy}
DB_NAME=${PLUMMY_DB_NAME:-plummy}
case $SOURCE in registry | build) ;; *) echo "PLUMMY_IMAGE_SOURCE must be registry or build" >&2; exit 2 ;; esac
case $VERIFY in auto | require | skip) ;; *) echo "PLUMMY_VERIFY_SIGNATURES: auto, require or skip" >&2; exit 2 ;; esac

say() { printf '==> %s\n' "$*"; }
fail() { printf 'upgrade: %s\n' "$*" >&2; exit 1; }

# git as the owner of the checkout, also under sudo: files it writes keep their owner.
OWNER=$(ls -ldn . | awk '{print $3}')
git_() {
  if [ "$(id -u)" -eq 0 ] && [ "$OWNER" != 0 ] && command -v sudo >/dev/null 2>&1; then
    sudo -u "#$OWNER" -- git "$@"
  else
    git "$@"
  fi
}

for tool in docker git awk; do
  command -v "$tool" >/dev/null 2>&1 || fail "$tool is required"
done
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required"
[ -r "$ENV_FILE" ] || fail "$ENV_FILE is missing (the environment of the stack, DEPLOYMENT.md §1.1)"

# ---------------------------------------------------------------------------------------------------------
# 1. The running installation.
CURRENT=$(docker compose exec -T backend cat /VERSION 2>/dev/null) \
  || fail "the stack is not running: start it (docker compose up -d --wait) and run the upgrade again"
CURRENT=$(printf '%s' "$CURRENT" | tr -d '\r\n')
[ -n "$CURRENT" ] || fail "cannot read the version of the running backend"
git_ diff --quiet HEAD -- || fail "tracked files have local changes (git status): an own CONFIG_FILE belongs \
outside the checkout (PLUMMY_CONFIG_FILE); commit or revert them first"

if [ "$HERE" = yes ]; then
  TARGET=$(tr -d '\r\n' < VERSION)
elif [ "$(git_ rev-parse -q --verify "refs/tags/v$TARGET^{commit}" || true)" != "$(git_ rev-parse HEAD)" ]; then
  # Another commit is checked out: fetch the tag, switch to it and continue with the script of that version.
  git_ fetch --quiet --tags origin 2>/dev/null || say "git fetch failed; using the tags present locally"
  git_ rev-parse -q --verify "refs/tags/v$TARGET^{commit}" >/dev/null || fail "there is no tag v$TARGET"
  [ "$TARGET" != "$CURRENT" ] || fail "$CURRENT is already installed"
  from=$(git_ rev-parse HEAD)
  git_ -c advice.detachedHead=false checkout --quiet "v$TARGET"
  if [ ! -f deploy/scripts/upgrade.sh ]; then
    git_ -c advice.detachedHead=false checkout --quiet "$from"
    fail "v$TARGET has no upgrade script: it is older than this one (downgrades are not supported)"
  fi
  say "code of v$TARGET checked out; continuing with its upgrade script"
  set -- "$TARGET" --previous-ref "$from"
  [ -z "$BACKUP_ROOT" ] || set -- "$@" --backup-dir "$BACKUP_ROOT"
  [ "$YES" = no ] || set -- "$@" --yes
  [ "$CHECK" = no ] || set -- "$@" --check
  [ "$ROLLBACK" = yes ] || set -- "$@" --no-rollback
  [ "$ALLOW_DEV" = no ] || set -- "$@" --allow-dev
  exec sh deploy/scripts/upgrade.sh "$@"
fi
[ "$TARGET" != "$CURRENT" ] || fail "$CURRENT is already installed"
PREVIOUS_REF=${PREVIOUS_REF:-v$CURRENT}
PREVIOUS_COMMIT=$(git_ rev-parse -q --verify "$PREVIOUS_REF^{commit}") \
  || fail "cannot find the code of the running version $CURRENT ($PREVIOUS_REF): pass --previous-ref"
TARGET_COMMIT=$(git_ rev-parse HEAD)
say "installed $CURRENT ($PREVIOUS_REF), upgrading to $TARGET"

# The optional embedding-service is usually started with --profile on the command line, which this script cannot
# see: without the profile it would be stopped as an orphan and not come back.
BACKEND_CONTAINER=$(docker compose ps -q backend 2>/dev/null || true)
PROJECT=""
[ -z "$BACKEND_CONTAINER" ] || PROJECT=$(docker inspect -f \
  '{{index .Config.Labels "com.docker.compose.project"}}' "$BACKEND_CONTAINER")
if [ -n "$PROJECT" ] && [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
  --filter "label=com.docker.compose.service=embedding-service")" ]; then
  profiles=${COMPOSE_PROFILES:-$(sed -n 's/^COMPOSE_PROFILES=//p' "$ENV_FILE" | tail -n 1)}
  case ",$profiles," in
    *,local-embeddings,*) ;;
    *)
      COMPOSE_PROFILES=${profiles:+$profiles,}local-embeddings
      export COMPOSE_PROFILES
      say "embedding-service is running: upgrading it too (profile local-embeddings)" ;;
  esac
fi

PG_CONTAINER=$(docker compose ps -q postgres 2>/dev/null || true)
PG_VOLUME=""
if [ -n "$PG_CONTAINER" ]; then
  PG_VOLUME=$(docker inspect -f \
    '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$PG_CONTAINER")
fi
ENV_BEFORE=$(mktemp)
cp "$ENV_FILE" "$ENV_BEFORE"

# ---------------------------------------------------------------------------------------------------------
# Rollback: whatever the stage, the previous code and .env come back; data only if the database was touched.
STAGE=prepare BACKUP="" DB_TOUCHED=no
back_to_previous_code() {
  unset PLUMMY_IMAGE_TAG PLUMMY_IMAGE_PREFIX
  cat "$ENV_BEFORE" > "$ENV_FILE"
  git_ -c advice.detachedHead=false checkout --quiet "$PREVIOUS_COMMIT"
}
rollback_commands() {
  echo "To roll back by hand:" >&2
  echo "  docker compose down --remove-orphans" >&2
  echo "  cp $BACKUP/env.before-upgrade $ENV_FILE && git checkout $PREVIOUS_COMMIT" >&2
  [ "$DB_TOUCHED" = no ] || echo "  docker volume rm ${PG_VOLUME:-<postgres-data volume>} && \
sh deploy/scripts/restore.sh $BACKUP --no-deletions" >&2
  [ "$DB_TOUCHED" = yes ] || echo "  docker compose up -d --wait" >&2
}
finish() {
  status=$?
  trap - EXIT INT TERM HUP
  if [ "$STAGE" = done ]; then rm -f "$ENV_BEFORE"; exit 0; fi
  [ "$status" -ne 0 ] || status=1
  case $STAGE in
    prepare)
      # Nothing was stopped: the old stack still serves.
      back_to_previous_code
      echo "upgrade: stopped before the maintenance window; $CURRENT still runs unchanged" >&2 ;;
    *)
      if [ "$ROLLBACK" = no ]; then
        echo "upgrade: FAILED in stage '$STAGE'; --no-rollback: the installation is left as it is." >&2
        rollback_commands
        exit "$status"
      fi
      echo "upgrade: FAILED in stage '$STAGE'; rolling back to $CURRENT" >&2
      docker compose down --remove-orphans || true
      back_to_previous_code
      if [ "$DB_TOUCHED" = yes ]; then
        if [ -z "$PG_VOLUME" ]; then
          echo "upgrade: the database is external: recreate it empty, then:" >&2
          echo "  sh deploy/scripts/restore.sh $BACKUP --no-deletions" >&2
          exit "$status"
        fi
        docker volume rm "$PG_VOLUME" >/dev/null
        sh deploy/scripts/restore.sh "$BACKUP" --no-deletions || {
          echo "upgrade: the restore failed too; the backup is $BACKUP" >&2; exit "$status"; }
      else
        docker compose up -d --wait --wait-timeout 600 || {
          echo "upgrade: the previous version did not start; see docker compose logs" >&2; exit "$status"; }
      fi
      running=$(docker compose exec -T backend cat /VERSION | tr -d '\r\n')
      echo "upgrade: rolled back; running $running. Backup: $BACKUP" >&2 ;;
  esac
  rm -f "$ENV_BEFORE"
  exit "$status"
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

set_env() { # set_env NAME VALUE: replace or append the line in the env file, keeping its owner and mode
  tmp=$(mktemp)
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"
  rm -f "$tmp"
}

# ---------------------------------------------------------------------------------------------------------
# 2. Images of the new version, while the old stack serves.
export PLUMMY_IMAGE_TAG="$TARGET"
if [ "$SOURCE" = registry ]; then
  export PLUMMY_IMAGE_PREFIX="$REGISTRY"
  say "pulling the images of $TARGET from $REGISTRY"
  docker compose pull --quiet || fail "cannot pull the images of $TARGET (air-gapped host or a version \
without published images: PLUMMY_IMAGE_SOURCE=build builds them from the code)"
  if [ "$VERIFY" != skip ]; then
    if command -v cosign >/dev/null 2>&1; then
      for image in $(docker compose config --images | sort -u); do
        cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com \
          --certificate-identity-regexp "^$REPOSITORY_URL/\.github/workflows/release\.yml@refs/tags/v" \
          "$image" >/dev/null 2>&1 || fail "the signature of $image does not verify"
      done
      say "image signatures verified (cosign)"
    elif [ "$VERIFY" = require ]; then
      fail "PLUMMY_VERIFY_SIGNATURES=require, but cosign is not installed"
    else
      say "cosign is not installed: signatures not checked (docs/guides/upgrade.md shows how)"
    fi
  fi
else
  export PLUMMY_IMAGE_PREFIX=plummy
  say "building the images of $TARGET (this takes a while)"
  docker compose build --quiet
fi

# ---------------------------------------------------------------------------------------------------------
# 3. Secrets added by the new version and the preflight in its images (nothing running is touched).
for file in deploy/prod/secrets/*; do
  [ ! -e "$file" ] || [ -r "$file" ] || fail "cannot read $file: run the upgrade as the user that ran \
init-secrets.sh (sudo sh deploy/scripts/upgrade.sh ...)"
done
sh deploy/prod/init-secrets.sh | grep -v '^kept ' || true
docker compose config --quiet || fail "the configuration does not fit $TARGET (above)"
dev_flag=""
[ "$ALLOW_DEV" = no ] || dev_flag=--allow-dev
say "preflight: upgrade path"
docker compose run --rm --no-deps -T migrate python -m plummy.cli upgrade check-path --from "$CURRENT" $dev_flag \
  || fail "the upgrade path is refused (above)"
for service in $(docker compose config --services); do
  case $service in backend | worker | worker-mail | worker-ingestion | scheduler | migrate) ;; *) continue ;; esac
  say "preflight: configuration of $service"
  # Without the database: the roles the new version adds exist only after split-db-roles.sh (maintenance window).
  docker compose run --rm --no-deps -T "$service" python -m plummy.check_config --no-database \
    || fail "$service does not start with this configuration (above; docs/guides/upgrade.md)"
done
say "release notes $CURRENT → $TARGET"
docker compose run --rm --no-deps -T migrate python -m plummy.cli upgrade notes --from "$CURRENT" < CHANGELOG.md \
  || true
if [ "$CHECK" = yes ]; then
  back_to_previous_code
  STAGE=done
  say "preflight passed: $CURRENT → $TARGET; nothing was changed"
  exit 0
fi
if [ "$YES" = no ]; then
  printf 'Stop PlummyKnowledge, back it up and upgrade to %s? [y/N] ' "$TARGET"
  read -r answer < /dev/tty || answer=""
  case $answer in y | Y | yes | YES) ;; *) fail "cancelled" ;; esac
fi

# ---------------------------------------------------------------------------------------------------------
# 4. Maintenance window: no users, no background tasks, then the backup.
STAGE=backup
say "maintenance window: stopping Nginx, workers and the scheduler"
for service in nginx scheduler worker worker-mail worker-ingestion; do
  docker compose stop "$service" >/dev/null 2>&1 || true
done
say "backup (backup.sh)"
sh deploy/scripts/backup.sh "$BACKUP_ROOT"
BACKUP=$(ls -dt "$BACKUP_ROOT"/plummy-* | head -n 1)
[ -f "$BACKUP/manifest.json" ] || fail "backup.sh wrote no manifest"
cp "$ENV_BEFORE" "$BACKUP/env.before-upgrade"
cat > "$BACKUP/upgrade.json" <<JSON
{"from": "$CURRENT", "from_commit": "$PREVIOUS_COMMIT", "to": "$TARGET", "to_commit": "$TARGET_COMMIT"}
JSON
say "backup: $BACKUP"

# ---------------------------------------------------------------------------------------------------------
# 5. Database roles and migrations.
STAGE=migrate
docker compose down --remove-orphans
set_env PLUMMY_IMAGE_TAG "$TARGET"
set_env PLUMMY_IMAGE_PREFIX "$PLUMMY_IMAGE_PREFIX"
DB_TOUCHED=yes
if [ -n "$PG_VOLUME" ]; then
  # New roles of this version (ADR-024, ADR-033); a no-op when they exist.
  sh deploy/scripts/split-db-roles.sh
fi
say "migrations ($TARGET)"
docker compose up -d --wait postgres redis
docker compose run --rm migrate
if [ "${PLUMMY_UPGRADE_FAULT:-}" = after-migrate ]; then
  echo "WARNING: PLUMMY_UPGRADE_FAULT=after-migrate (tests only): failing on purpose" >&2
  fail "injected fault after the migrations"
fi

# ---------------------------------------------------------------------------------------------------------
# 6. The new stack.
STAGE=start
say "starting $TARGET"
docker compose up -d --wait --wait-timeout 600 --no-build
running=$(docker compose exec -T backend cat /VERSION | tr -d '\r\n')
[ "$running" = "$TARGET" ] || fail "the backend runs $running instead of $TARGET"
installed=$(docker compose exec -T postgres psql -U "$DB_USER" -d "$DB_NAME" -Atc \
  'SELECT installed_version FROM instance_state' | tr -d '\r\n')
[ "$installed" = "$TARGET" ] || fail "the database records version '$installed' instead of $TARGET"
STAGE=done
say "upgraded $CURRENT → $TARGET. Backup: $BACKUP"
echo "Sign in, check search and a cited answer. Release notes: $REPOSITORY_URL/releases/tag/v$TARGET"

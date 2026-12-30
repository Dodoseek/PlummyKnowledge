# Upgrade

## What a release promises

From 1.0.0, PlummyKnowledge follows Semantic Versioning for its public contract: the REST API and SSE, audit
events, the CLI, environment variables and the configuration file, `compose.prod.yaml` with `deploy/scripts/`, and
the backup format ([ADR-025](../adr/0025-semver-and-contract-stability.md)):

- **patch** (`1.2.3` → `1.2.4`): fixes only;
- **minor** (`1.2` → `1.3`): new features; nothing you rely on is removed, only marked deprecated;
- **major** (`1.x` → `2.0`): may break the contract; the release notes describe every manual step.

Any 1.x release upgrades from any earlier 1.x, and any release from 0.5.0 or later, without manual steps. Security
fixes are published for the latest minor release. Downgrades are not supported: going back means restoring the
backup made before the upgrade, which the upgrade script does for you when something fails.

## Knowing that a release is out

Releases are listed on [GitHub Releases](https://github.com/Dodoseek/PlummyKnowledge/releases); watch the
repository for releases to get an email. The installation can also check itself: set

```bash
UPDATE_CHECK_ENABLED=true
```

in `deploy/prod/.env` and restart the stack. A background task then asks the public GitHub API for the newest
stable release every 6 hours (no data about your installation is sent, only an anonymous request), and
administrators with `system.settings.read` see a notice on the Settings page and a dot on the account menu. The
check is off by default; with it off nothing leaves your network. It needs outbound HTTPS to `api.github.com`; a
proxy or firewall that blocks it shows as "The last check failed" on the Settings page
([ADR-041](../adr/0041-upgrade-of-existing-installations.md) §7).

## Upgrade with one command

From 1.2.0, `deploy/scripts/upgrade.sh` does the whole upgrade
([ADR-041](../adr/0041-upgrade-of-existing-installations.md)). In the repository you installed from, in `tmux` or
`screen`:

```bash
sudo sh deploy/scripts/upgrade.sh 1.3.0 --backup-dir /srv/plummy-backups
```

What it does, in order:

1. Reads the running version and refuses a downgrade, the same version, a development version, or a version older
   than 0.5.0. A major upgrade is allowed, with a warning: read its notes first.
2. Checks out tag `v1.3.0` and continues with the script of the new version.
3. Gets the images of the new version while the old one still serves: pulls the signed images from
   `ghcr.io/dodoseek/plummyknowledge` (and verifies their signatures when `cosign` is installed), or builds them
   from the tag (`PLUMMY_IMAGE_SOURCE=build`, for hosts without access to the registry).
4. Adds secrets the new version needs (`init-secrets.sh` never changes an existing one).
5. Preflight in the new images: the upgrade path and the configuration of every service. A setting the new version
   rejects stops the upgrade here, with nothing changed.
6. Prints the release notes between the two versions — upgrade notes, security, deprecated, removed and changed
   entries in full — and asks to continue (`--yes` skips the question).
7. Opens the maintenance window: stops Nginx, the workers and the scheduler, and runs `backup.sh` into
   `--backup-dir`. The copy also holds the previous `.env`.
8. Prepares the database roles, runs the migrations, starts the new stack and checks that it reports the new version.

Any failure after step 7 rolls back by itself: the previous code, `.env` and images come back, and if the
migrations had started, the database volume is replaced by the backup. Nobody could change data after the dump,
so nothing is lost. Interrupting the script (Ctrl+C, a closed SSH session) rolls back too.

Useful options:

| Option | Effect |
|---|---|
| `--check` | Steps 1–6 only: prints the notes and the preflight result; the code goes back, nothing else changes |
| `--yes` | Do not ask before the maintenance window |
| `--no-rollback` | Leave a failed upgrade as it is to investigate it; the script prints the commands to roll back |

| Environment | Effect |
|---|---|
| `PLUMMY_IMAGE_SOURCE=build` | Build the images from the tag instead of pulling them |
| `PLUMMY_REGISTRY` | Pull from your own mirror of the images |
| `PLUMMY_VERIFY_SIGNATURES=require` | Refuse to continue without `cosign`; `skip` turns the check off |
| `COMPOSE_FILE`, `COMPOSE_ENV_FILES`, `COMPOSE_PROFILES` | As for `backup.sh`: your override files, env file and profiles (`COMPOSE_PROFILES=s3` with the bundled S3 server). The profile of a running `embedding-service` ([local BGE-M3](local-models.md)) is added by itself |

The script writes `PLUMMY_IMAGE_TAG` (and `PLUMMY_IMAGE_PREFIX` for the registry) into `deploy/prod/.env`, so a
plain `docker compose up -d` later starts the same version. Images of the previous version stay on the host until
you remove them (`docker image prune`): the rollback needs them.

After the upgrade, sign in and check search and an answer with a citation. The audit log records the upgrade as
`system.upgraded` with both versions.

### Verifying the images yourself

The release workflow signs every image without keys and attaches build provenance. With
[cosign](https://docs.sigstore.dev/cosign/system_config/installation/) installed, the script checks them; by
hand:

```bash
cosign verify ghcr.io/dodoseek/plummyknowledge/backend:1.3.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github.com/Dodoseek/PlummyKnowledge/\.github/workflows/release\.yml@refs/tags/v'
```

### An external PostgreSQL

The script backs up an external database too, but does not drop it on a rollback. If a rollback is needed after
the migrations started, it stops and prints what to do: recreate the database empty, then run
`sh deploy/scripts/restore.sh <backup> --no-deletions`.

## From 1.1.0 and earlier

Releases before 1.2.0 have no upgrade script. Check out the new release first, then run its script; it finds the
code of the running version by its tag:

```bash
git fetch --tags && git checkout v1.2.0
sudo sh deploy/scripts/upgrade.sh 1.2.0 --backup-dir /srv/plummy-backups
```

## Manual upgrade

Without the script (for example a stack that is not managed from a git checkout):

1. **Back up** ([Backup and restore](backup-restore.md)).
2. **Check out the new release:** `git fetch --tags && git checkout vX.Y.Z`.
3. **Do the manual steps** from the release notes, if any.
4. **Rebuild and restart:**

   ```bash
   docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 up -d --build --wait
   ```

   `migrate` applies the database migrations and grants before the other services start, and records the installed
   version. Keep the same `-f` override files and `--profile` you use normally.
5. **Check** readiness (`/api/v1/health/ready`), sign-in, search and an answer with a citation.

## From versions before 0.5.0

0.5.0 split the database into a schema owner and a runtime role. Upgrading an installation created earlier needs
one manual step, once:

1. Back up.
2. `git checkout v0.5.0` (or later).
3. `sudo sh deploy/prod/init-secrets.sh`: creates the runtime role password, moves the old connection URL to the
   schema owner, and creates a new one for the services.
4. `sudo sh deploy/scripts/split-db-roles.sh`: creates the runtime role in the bundled PostgreSQL. It is safe to run
   again.
5. Start the stack as above. From 0.5.0 on, `upgrade.sh` works.

With an external PostgreSQL, create the runtime role yourself instead of step 4
([DEPLOYMENT.md §6.1](../DEPLOYMENT.md#61-postgresql-роли-и-расширения-adr-011-adr-024-реализовано)).

## How this is tested

Every change in CI installs the latest release with data (users, documents, a cited answer), upgrades it to the
change with `upgrade.sh`, and checks that the data is still there. The same job first breaks an upgrade on purpose
right after the migrations and checks that the rollback brings the previous version back with its data.

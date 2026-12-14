# SQLite deployment and migrations

Status: Active. Repository configuration checked 2026-09-04.

SQLite is the selected development and production database (operator decision
recorded with rejected Plan 046). PostgreSQL-related settings, dependencies
and legacy Compose services are not a supported production deployment recipe.
Do not infer a PostgreSQL migration roadmap from their presence.

## Configuration authority

`noticiencias/config_manager.py` resolves built-in defaults, `config.toml`,
repo-root `.env` and process environment. `news_collector/config/settings.py`
exposes the runtime facade. The committed database path is `data/news_v3.db`;
overrides may select another file. Confirm the effective path before any
inspection, backup or migration. `docs/config_fields.md` documents schema
defaults, which can differ from values committed in `config.toml`.

## Schema ownership

`news_collector/storage/database.py` creates missing tables through SQLAlchemy
metadata, but that does not upgrade existing table definitions. Alembic
revisions under `alembic/` own schema evolution.

From the backend repository with its bootstrapped environment:

```bash
.venv/bin/python scripts/check_migration_revision.py
make migrate
.venv/bin/python scripts/check_migration_revision.py
```

The revision checker reads migration state without applying migrations.
`make migrate` applies them to the configured database. `make admin` and `make serve`
do not run migrations automatically, so migrate explicitly during setup/deployment.

`tests/test_database_migrations.py` covers disposable SQLite upgrades,
idempotence, model/schema parity and supported downgrade roundtrips. Its
exceptions for historical incomplete downgrades are not production rollback
instructions.

## Hosted configuration and single-host OCI VM consolidation

`Dockerfile.serving` and `docker-compose.serving.yml` define the single-host
serving + Cloudflare Tunnel deployment. `docker-compose.serving.yml` mounts
`./data:/app/data` and `./config.toml:/app/config.toml:ro`, binds uvicorn to
`127.0.0.1:8000`, configures a container healthcheck on `/api/v1/health`, and
runs `SERVING_ROLE=full` by default so scheduled host collector runs and the
serving/admin API share **one durable SQLite WAL database** on the same VM.
Run `make migrate` on the host before starting or updating the stack, and run
`.venv/bin/python scripts/backup_sqlite.py --source data/news_v3.db --dest-dir data/backups --keep 14`
on a daily timer for WAL-safe online backups with `PRAGMA quick_check`
verification.

`fly-serving.toml` and `fly-tunnel.toml` remain as minimal stateless
webhook-relay scaffolding (no persistent SQLite volume or Alembic release step);
prefer the single-host `docker-compose.serving.yml` stack when durable shared
publication state is required.

The older `docker-compose.yml` is legacy local scaffolding, not a
production-parity or current Astro admin stack.

## Single-writer assumption (source catalog)

`SourceCatalogWorkflow` (plan 060 / Phase 4b) serializes `sources.yaml`
mutations with an advisory `fcntl.flock` on a `sources.yaml.lock` file and
writes atomically (same-directory temp file + `os.replace`). This assumes a
**single writer process**: the tracked deployment (`Dockerfile.serving` runs
plain uvicorn, `docker-compose.serving.yml` defines one `serving` service,
SQLite is the chosen production database) satisfies it, but the advisory
lock does **not** protect against a second concurrently-deployed instance.

If the deployment ever becomes multi-instance, catalog mutation must be
revisited first — a Git-backed write path or a real distributed lock —
before re-enabling concurrent catalog edits.

## Operational procedure

1. Identify the configured SQLite file, its owner process and current revision.
   Preserve a consistent SQLite backup, including committed WAL state; a raw
   copy of only the main file while writers are active is not a restore proof.
   See [SQLite WAL documentation](https://www.sqlite.org/wal.html#the_wal_file).
2. Stop or drain relevant writers before a migration maintenance window.
   Assign one migration owner; do not run concurrent Alembic upgrades.
3. Apply the reviewed migration, then confirm the revision before starting
   consumers. Keep a record of the release and backup used.
4. Prefer a forward repair for migration failures. A downgrade can lose data;
   review its implementation and test recovery against a disposable restored
   copy before applying it to an operational database.
5. Rehearse backup restoration and health checks in isolation. Record timing,
   revision and integrity results before stating recovery guarantees.

For a fresh development database, configure a new disposable SQLite path and
migrate it. Do not delete the default database as a routine reset: it may hold
editorial work or publication identity evidence.

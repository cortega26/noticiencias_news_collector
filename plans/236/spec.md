# Plan 236: Compose Refinery profile and repository hygiene

## Goal

Make the legacy Refinery Compose profile use its pinned dependency set, remove
only verified dead tracked temporary data and dead Python-version fallbacks,
replace the silent SQLite exception suppression, and document least-privilege
R2 access for report reconciliation.

## Decisions and contracts

- Preserve the default Docker image and `apps/refinery/` as the documented
  legacy fallback. Add only a dedicated `refinery` stage and point the existing
  `app` Compose profile at that stage.
- Allow only `requirements-refinery.lock` through the root `.dockerignore`
  allowlist so the refinery stage can copy its pinned dependencies without
  exposing local data to the build context.
- Install `requirements-refinery.lock` with the same hash-checking discipline
  as the existing stages; do not edit any dependency lock.
- Remove the four named `temp_*` directories only if the plan's reference scan
  finds no tests, scripts, collector code, or active documentation references.
- Keep only built-in `tomllib` imports because `requires-python >=3.13`.
- Catch `sqlite3.OperationalError` narrowly in `verify_fix.py` and log the
  skipped table and error; do not hide unrelated exceptions. Add a real SQLite
  regression test that proves the reset continues and the skipped table is
  logged.
- State that report reconciliation needs Object Read and List on
  `noticiencias-reports`, with no write permission.
- Refresh `audit/00_inventory.json` only if the checker demonstrates drift.

## Acceptance criteria

1. The `refinery` Compose service builds the dedicated stage with the pinned
   Refinery requirements; its lockfile is in the build context while the
   default stage and profile remain unchanged.
2. There are no active references to the four removed temporary directories,
   and none of their paths remain tracked.
3. Both affected modules import `tomllib` directly; `make deps-check` has no
   `tomli` DEP003 finding.
4. `verify_fix.py` logs and skips only SQLite operational errors; a regression
   test verifies the table cleanup continues.
5. The local runbook states the exact minimum R2 read/list permissions.
6. Required lint, docs, deps, inventory, targeted tests, type, and quality gates
   pass on the committed tree, or a clean-base pre-existing blocker is recorded.

## Verification

- Before changes: `make lint`, `make docs-check`, reference scan for all four
  directories, and baseline `make deps-check`.
- Compose: `docker compose config --quiet`; build `refinery` if Docker is
  available, otherwise parse YAML and record the unavailable build evidence.
- Python: `make deps-check`, focused config/security and `verify_fix` tests, `make lint`,
  `make docs-check`, `make inventory-check`, `make type`, and `make quality`.
- Remove temporary paths only after the stop-condition scan is empty. Refresh
  inventory only if `make inventory-check` reports those deletions.
- Review the exact staged paths and run required checks on the committed tree.

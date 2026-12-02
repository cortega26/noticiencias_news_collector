# Plan 224 validation results

## Passed

- Focused source-health regression set:
  `.venv/bin/pytest tests/unit/serving/test_source_health_api.py tests/test_source_health_schema.py tests/unit/test_diagnostics.py tests/unit/storage/test_source_health_snapshot.py -q --no-cov`
  — **21 passed**. GET status coverage includes legacy snapshots without a
  usable timestamp (`stale`) and timestamps more than five minutes in the
  future (`invalid`).
- Atomic snapshot storage has **100% line and branch coverage** after adding
  replace-failure cleanup and temporary-file creation failure cases.
- `make test-contracts` — **311 passed**, 90.84% contract coverage.
- `make test-boundaries` — **3 passed**.
- `make lint` — all checks passed.
- `make typecheck` — no issues in the configured fast typecheck set.
- `make docs-check` — 15 docs checked; no drift.
- `make admin-contracts-generate` completed; `make admin-contracts-check` passed.
- `npm run lint --prefix apps/admin` — passed after a line-level comment
  explains the secret-scanner false positive on the OpenAPI schema name.
- `make admin-test` — **102 passed** across 5 files.
- `make admin-build` — Astro check reported 0 errors, warnings, or hints; all
  10 static admin pages built.
- Current npm security gates initially found patched transitive releases for
  both Admin and editorial eval. Lockfile-only updates clear the Admin audit;
  scoped editorial-eval overrides clear its audit while preserving Promptfoo
  `0.126.0`. `make editorial-eval-replay` passed with its expected negative
  control exit of 100.
- Workflow YAML parsed and its upload shell block passed `bash -n`.
- `git diff --check` — clean.

`yamllint -d relaxed .github/workflows/daily_collector.yml` returned success
with line-length warnings on existing lines 34, 37, and 50.

## Local HTTP test limitation

The existing Starlette `TestClient` request to the source-health GET test timed
out in `handle_request`. The same hang reproduces with a minimal FastAPI sync
route and with a trivial local AnyIO thread call. The source-health route tests
therefore call the registered route handlers and auth dependencies directly;
the over-limit request is still exercised through ASGI and returns HTTP 413
before the sync handler is dispatched. A successful HTTP request through the
local sync-handler threadpool remains unverified.

## Deferred checks and external state

- Broad `make type` and `make test` were deferred to keep the nearly 5K-test
  suite out of the development loop. Run the broad suite at the CI or
  pre-integration checkpoint.
- Production `SOURCE_HEALTH_INGEST_TOKEN`, GitHub secret, repository URL
  variable, deployment, and live upload were not configured or executed. The
  scheduled workflow will warn and skip upload until those values are set.

## Production compatibility backport (pre-deployment)

- Backport base: production API and admin contract hashes match commit
  `04016ca8f15dd3db8f59c09fc08451f1799386a`; this branch is isolated from the
  dirty primary checkout.
- Production runtime reports FastAPI `0.141.1`, Pydantic `2.13.5`, and
  Starlette `1.7.0`. The source-health write directory does not yet exist;
  `/opt/noticiencias-serving/data` is owned by the service account, so the
  atomic writer can create it.
- The backport changes only source-health contracts, API admission/auth/status
  handling, and atomic file storage. It changes no database model, migration,
  dependency, or unrelated serving route.
- Its source contract includes the current collector's `unknown` operational
  state and `failure_count` field, so the merged workflow payload validates.
- On the backport, the focused source-health schema/API/storage set passed:
  **11 passed**. `ruff check`, `black --check`, and `git diff --check` passed.
- Backport contract suite: **171 passed**; serving boundary suite: **3 passed**.
- Local verification used Starlette `1.6.0`; production is on `1.7.0`. The
  authenticated production smoke check after deployment remains the final
  compatibility proof.

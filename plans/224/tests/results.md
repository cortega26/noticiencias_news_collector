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
- Production values were intentionally absent during the local implementation;
  the later authorized activation and upload attempt are recorded below.

## Production activation attempt and method fix

- The authorized compatibility backport `bdd1f60b` is deployed to the
  production serving host. Only source-health contracts, API handling, and
  atomic snapshot files were replaced; no database schema or dependency was
  changed. The service restarted with local and public `/readyz` returning
  `{"status":"ready"}`.
- The dedicated service/Actions token and repository URL variable are
  configured. The secret value is not recorded here.
- Workflow-dispatch run `47000967373` completed collection and produced the
  local export, then failed the upload step with HTTP 405. The cause was that
  `curl --data-binary` defaults to POST while the API endpoint accepts PUT.
- The upload now passes `--request PUT`. A focused regression test failed
  before this fix and passes afterward; the upload shell passes `bash -n`, and
  targeted Ruff/Black checks pass.
- After the PUT fix merged as `c4b01886fd40c2f0492fcf87d3b2813c5920da72`,
  workflow-dispatch run `47003257090` completed successfully. Collection,
  ephemeral export verification, and the authenticated source-health upload
  all passed.
- The production admin GET returned HTTP 200 with `status=available` and
  `generated_at=2026-12-03T00:28:55.209158Z`, confirming the uploaded snapshot
  is readable by the serving API. The workflow did not commit the ephemeral
  article export.

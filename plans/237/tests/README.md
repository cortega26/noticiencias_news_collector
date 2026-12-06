# Plan 237 regression evidence

## Pre-change baseline

- `make lint`: passed; 789 files unchanged and all checks passed.
- `make type`: configured mypy check passed with no issues in 3 source files.
  Its coverage run reached 20% and reported per-test timeouts in
  `tests/unit/serving/test_serving_import_surface.py` and
  `tests/unit/logic/workflows/test_collection_run_workflow.py`, then produced
  no output for about 90 seconds. I interrupted the stalled baseline with
  Ctrl+C (exit 130).
- The collector checkout already contained a modification to
  `data/exports/latest_articles.json`; it is unrelated to this plan.

## Required behavior

- Real workflow storage tests prove progress events are appended in order,
  consecutive duplicate snapshots are suppressed, the per-run cap is reported,
  and a history-write failure does not alter the workflow outcome.
- Admin API tests prove the run list requires admin authentication, accepts only
  the two supported run types, applies its limit, sorts deterministically, and
  returns event history for named active and terminal runs.
- Admin client tests prove the shell distinguishes ready, database-not-ready,
  and unreachable states; the Triage activity view renders loading, empty,
  stale, error, active, terminal, and pre-history states from API responses.
- Existing collect/publish queue-refresh, authentication, image-wait, and batch
  behavior remains covered by the current admin and workflow suites.

## Post-change validation

- `make lint`: passed; 791 files unchanged and all lint checks passed.
- `make test-contracts`: 311 passed; 90.99% coverage.
- `make test-boundaries`: 3 passed.
- Focused progress-history and workflow persistence tests: 6 passed in 0.50s.
- Targeted mypy check on the changed backend modules: passed.
- `make admin-contracts-check`: passed; exported OpenAPI and generated
  TypeScript declarations are current.
- `make docs-check`: passed; 15 docs checked.
- `make docs-review`: passed; active reviews cover
  `docs/PIPELINE_CONTRACTS.md` and `docs/PRODUCT_FLOW.md`.
- `make inventory-check`: passed; `drift_count` 0.
- Admin app: `npm test` passed (7 files, 116 tests); `npm run lint` passed;
  `npm run check` passed (37 files, 0 errors/warnings/hints); `npm run build`
  passed (10 pages).
- The admin API tests for the run-list route were authored. HTTP `TestClient`
  requests hang at the existing RequestID middleware's `call_next`; an
  `ASGITransport` smoke hit the same stall. A separate direct invocation of
  the registered route endpoint against temporary SQLite verified the sorted
  history payload, safe summary allowlist, and admin-token dependency. This
  handler smoke does not prove the complete HTTP middleware path.
- Post-change `make type` passed mypy, then reported unrelated failures and
  per-test timeouts during coverage at about 25%; it made no progress for over
  60 seconds and was interrupted with Ctrl+C (exit 130). The pre-change run
  showed the same kind of coverage stall.
- `make test` collected 4,799 tests. It showed existing-looking failures in
  `tests/test_reliability_features.py` and `tests/scripts/test_admin_stack.py`,
  and timeouts in collector/scoring/image-security tests. It reached about 41%,
  then made no progress for over 60 seconds at
  `tests/unit/scoring/test_feature_scorer.py` and was interrupted with Ctrl+C
  (exit 130). The full suite did not complete.

## Manual preview

- Previewed the built static admin app at `1280x900` using local fixture API
  responses only. Verified the readiness indicator, recent collection and
  publication runs, active progress steps, terminal result details, and the
  `waiting_for_image` state. No collection or publication action was started.
- At `375x812`, the existing `Consola de escritorio` message is shown;
  document and body widths both equal 375px, and the clean mobile reload had
  no console errors. The desktop preview also had no console errors after the
  fixture responses were installed.
- These fixtures are visual evidence only. No production backend, live run,
  deployment, or public runtime was exercised.

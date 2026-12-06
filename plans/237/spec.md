# Plan 237: Triage operations console and backend run history

## Goal

Make the Astro admin shell visibly connected to the serving API and make
collection/publication operations inspectable from `/triage`, both while they
run and after they finish.

## Current evidence

- `GET /v1/admin/collect/status` and `GET /v1/admin/publish/status` read durable
  `workflow_runs` rows and return the latest run or one requested by ID.
- The backend persists one latest `progress` snapshot in
  `workflow_runs.run_metadata`; the UI polls that snapshot to draw the current
  phase and step.
- There is no API to list recent collection/publication runs and no retained
  sequence of phase updates. A progress bar therefore cannot answer what
  happened earlier in the run or show completed runs after navigating away.
- `/readyz` is an existing read-only probe that confirms the serving API can
  query the configured database.

## Decisions and contracts

1. Keep history in the existing `workflow_runs.run_metadata` JSON; no database
   migration or new event table. Record backend progress callbacks as typed
   snapshots, deduplicate consecutive identical snapshots, and cap each run at
   250 events. Older runs remain readable but have no reconstructed event
   history. Recording is advisory and must never block a workflow.
2. Add typed, authenticated `GET /v1/admin/runs` with an optional
   `collection`/`publication` filter and a validated limit. Order by
   `started_at DESC, id DESC`; return run identity, status, timestamps, safe
   summary/error fields, current progress, and event count. Keep detail on the
   existing per-run status routes, extended additively with event history and
   an `events_truncated` signal.
3. Show a shared backend readiness indicator in the admin shell using the
   existing `/readyz` endpoint. Distinguish a network failure from an API
   response that reports the database is unavailable; include the last
   successful check time.
4. Add an operations panel to `/triage`: active and recent runs, collection /
   publication filters, manual refresh, selected-run detail, and a readable
   chronological activity log. The API response is the sole source of run
   state. Show a clear empty/unavailable state, and explain when an older run
   predates event history instead of inventing events.
5. Keep existing article triage, collect, publish, batch, and image-wait
   behavior. Use the current graphite/amber visual identity with a stronger
   hierarchy and keyboard-accessible controls. Do not change workflow meaning,
   publication gates, credentials, or deployment state.
6. Preserve the pre-existing checkout modification to
   `data/exports/latest_articles.json`. No commit, push, PR, merge, or deploy is
   part of this plan.

## Acceptance criteria

1. The app shell reports real serving/database readiness and a recent-check
   timestamp; it does not present static text as proof of connectivity.
2. An authenticated run-list request returns deterministic, bounded,
   typed collection/publication history and never includes unrelated run types.
3. Status requests for active and terminal runs return the retained backend
   progress events. Repeated identical snapshots do not create log noise;
   hitting the cap is reported to the UI.
4. Progress-history write failures remain advisory. Existing run completion,
   publication, collection, and recovery semantics are unchanged.
5. `/triage` can select a recent run and show its status, duration, result/error,
   current backend step, and event timeline. Older runs with no telemetry say
   that their step history was not recorded.
6. Run history and progress remain behind the existing admin authentication.
   The UI works with loading, empty, stale, network-error, database-not-ready,
   and invalid-token states, and does not expose the admin key in the DOM.
7. Admin contracts are regenerated from OpenAPI, active API/product-flow docs
   describe the new behavior, and the existing article queue actions continue
   to work.

## Scope

- Backend contracts, collection/publication progress persistence and status
  workflows, the authenticated serving read API, and relevant regression tests.
- Astro admin API/types, shared shell readiness display, and the Triage
  operations panel and focused client tests.
- OpenAPI/generated TypeScript artifacts and `docs/PIPELINE_CONTRACTS.md` /
  `docs/PRODUCT_FLOW.md`.
- This plan's status ledger and verification evidence.

## Verification

### Backend

- Focused workflow and API regressions:
  `pytest -q tests/unit/logic/workflows/test_collection_run_workflow.py tests/unit/logic/workflows/test_publication_run_workflow.py tests/test_serving_admin_api.py`.
- Contract and workflow-boundary gates: `make test-contracts` and
  `make test-boundaries`.
- Required baseline: `make lint`, `make type`, and `make test`.
- Contract generation/drift: `make admin-contracts-generate`, then
  `make admin-contracts-check`.
- Documentation and inventory: `make docs-check` and `make inventory-check`.

### Admin app

- `npm --prefix apps/admin test`, `npm --prefix apps/admin run lint`,
  `npm --prefix apps/admin run check`, and
  `npm --prefix apps/admin run build`.
- Preview the UI with fixture API responses at 375px and 1280px. Check keyboard
  use, connection/error states, recent-run selection, terminal and active logs,
  console errors, and horizontal overflow. Do not start a real collection or
  publication run for visual verification.

### Review

- Review the full scoped diff and confirm `data/exports/latest_articles.json`
  remains untouched by this task.

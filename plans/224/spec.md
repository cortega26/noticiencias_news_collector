# Plan 224: Deliver source-health snapshots to the serving API

## Status

- Priority: P1
- Effort: M
- Risk: High — authenticated serving and workflow boundary
- Depends on: none
- Category: reliability and observability

## Problem

The collector writes data/exports/source_health.json on the ephemeral GitHub
Actions runner. The production serving service reads that path under
/opt/noticiencias-serving, where the file is absent. The GET endpoint currently
returns HTTP 200 with an empty sources array for a missing file, hiding the
handoff failure.

The collector export is an envelope containing a sources mapping. The existing
GET path treats any mapping as a flat source map, so it also mishandles the
collector's current envelope when a file is present.

## Goals and acceptance criteria

1. Send the completed source-health snapshot from the daily collector workflow
   to production over HTTPS without committing runtime exports.
2. Protect snapshot writes with a dedicated SOURCE_HEALTH_INGEST_TOKEN. This
   credential can only replace the source-health snapshot and is distinct from
   ADMIN_API_KEY and WEBHOOK_API_KEY.
3. Admit at most 1 MiB after authenticating and before JSON parsing, validate
   the snapshot against the typed source-health contract, and persist it
   atomically at the same path used by the serving GET endpoint.
4. Return source records from both the new envelope and legacy flat-map format.
   Add response metadata that distinguishes available, missing, invalid, and
   stale snapshots. A snapshot older than 96 hours is stale; expose its
   generated_at timestamp.
5. Keep the scheduled collection job running if delivery configuration is
   absent, but emit a clear workflow warning. If delivery is configured and
   authentication or storage fails, fail the upload step visibly.
6. Update the backend contract docs and generated Astro admin OpenAPI/TypeScript
   artifacts. Add regression tests for auth scope, validation, atomic storage,
   parsing, and freshness states.
7. Preserve all existing workspace changes. Do not deploy, create credentials,
   or alter production configuration as part of this local implementation.

## Design decisions

- The canonical snapshot shape is generated_at plus sources keyed by source_id.
- generated_at is UTC and required for uploads. Existing flat files remain
  readable; their newest per-record last_run is used as a fallback timestamp.
  If no usable timestamp exists, the data is returned with stale status.
- The serving API writes through a focused storage function using a temporary
  file in the destination directory followed by atomic replacement.
- The upload route uses the existing bounded-body admission class, checks auth
  before parsing, and rejects request bodies larger than 1 MiB with HTTP 413.
- GET continues to use ADMIN_API_KEY. PUT uses only
  SOURCE_HEALTH_INGEST_TOKEN with constant-time Bearer comparison and fails
  closed when the variable is unset.
- The workflow reads SOURCE_HEALTH_UPLOAD_URL from a repository variable and
  SOURCE_HEALTH_INGEST_TOKEN from a repository secret. Missing values produce
  a warning; configured upload URLs must use HTTPS.
- Snapshot freshness threshold is 96 hours, matching the Mon/Wed/Fri schedule
  with one missed-run grace period.

## Scope

- Source-health contract and collector export metadata.
- Atomic source-health snapshot storage.
- Authenticated PUT and status-aware GET in the serving API.
- Daily collector upload step.
- Pipeline contract, CI workflow, contract inventory, and generated admin API
  types.
- Targeted contract and serving tests.

## Verification

- Run the focused source-health handoff tests first, including oversized-body
  rejection before JSON parsing.
- Run `make admin-contracts-generate` and `make admin-contracts-check`.
- Run `make test-contracts`, `make test-boundaries`, `make lint`,
  `make typecheck`, `make docs-check`, plus the admin UI tests/build.
- Defer broad `make type` and `make test` during this iteration to keep the
  nearly 5K-test suite out of the development loop. The focused tests and
  boundary suites provide the local proof set; the broad suite remains a CI or
  pre-integration checkpoint.
- Review the final diff and verify no generated article export or credential
  was added to version control.
- Production activation remains a separate step after setting the matching
  dedicated token in the service environment and GitHub Actions, plus the
  SOURCE_HEALTH_UPLOAD_URL repository variable.

## Risks and limits

- Production visibility will remain missing until the dedicated token and
  upload URL are configured outside the repository.
- A live collection and upload are not run during local implementation because
  that would trigger external collection and production state changes.
- The 96-hour stale threshold must be revisited if the collection schedule
  changes.

## Production compatibility backport

The serving host is pinned to `04016ca8f15dd3db8f59c09fc08451f1799386a`, while
`main` contains 559 additional commits and database migrations. The production
rollout must therefore backport only the source-health contract, atomic file
writer, bounded request admission, scoped PUT authentication, and status-aware
GET parsing onto that exact deployed baseline. Do not sync the full `main`
tree or apply unrelated database migrations as part of this feature.

Acceptance criteria for the backport:

- It imports and starts against the host's installed FastAPI, Starlette, and
  Pydantic versions without changing dependencies.
- PUT remains scoped to `SOURCE_HEALTH_INGEST_TOKEN`, rejects bodies over 1 MiB,
  and atomically replaces the snapshot without using the application database.
- GET continues to use `ADMIN_API_KEY` and distinguishes missing, invalid,
  stale, and available snapshots, including the existing legacy flat format.
- Focused source-health tests pass on the backport before any production write.
- Deployment replaces only the reviewed serving files; the host's SQLite
  schema and all other runtime files remain untouched.

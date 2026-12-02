# Plan 224 TODO

- [x] Confirm production working directory and missing artifact.
- [x] Confirm the scheduled workflow does not persist the source-health export.
- [x] Confirm current export envelope, GET behavior, and scoped-auth conventions.
- [x] Add regression tests for authenticated upload, payload validation, stored
      snapshot parsing, and missing/invalid/stale status.
- [x] Add typed snapshot and response contracts with generated_at metadata.
- [x] Add atomic source-health snapshot storage and the scoped upload route.
- [x] Update GET parsing and freshness status while preserving legacy flat maps.
- [x] Add the daily workflow upload step and explicit configuration warning.
- [x] Update docs and regenerate/check admin API contracts.
- [x] Run targeted, contract, serving-boundary, lint, typecheck, docs, and admin
      UI validation; record evidence in tests/results.md. Defer the broad suite
      during iteration to avoid slowing the improvement loop.
- [x] Leave production deployment and credential provisioning for a separately
      authorized operations step.

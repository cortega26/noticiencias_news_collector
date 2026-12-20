# Plan 267 — Todo Checklist

## Spec & Planning
- [x] Audit publication identity, checkpoints, prompts, source integrity, and frontend date consumers
- [x] Write `plans/267/spec.md` with migration/compatibility plan (LAW-B5)
- [x] Register Plan 267 in `plans/README.md`

## Backend Implementation (`noticiencias_news_collector`)
- [x] Persist UTC `publication_date` in `WorkflowRun.run_metadata` (`PublicationRunWorkflow._enqueue` and `PublicationCheckpointRepository.standalone`) and add `get_publication_date(run_id)`
- [x] Update `PublicationIdentityResolver.resolve()` / `_derive_date()` to accept explicit `publication_date` (UTC, fail-closed, no runtime clock)
- [x] Wire `publication_date` through `run_publication_batch`, `run_publication_pipeline`, and `RefineryEngine` (including single UTC date for standalone batches across `00:00 UTC` and `identity_resolved` stage telemetry)
- [x] Extract UTC `source_published_date` in `EditorialInput` and thread into `PublicationArtifactInput` + `ground_sources` to preserve `sources[].date`
- [x] Thread `publication_date` and `source_published_date` into `EditorAgent` `editor_context`, `_cache_revision`, and `config/prompts.yaml`
- [x] Update `docs/AGENTS.md` and `docs/PIPELINE_CONTRACTS.md`

## Frontend Implementation (`noticiencias`)
- [x] Update `scripts/analytics/article-dataset.mjs` to resolve `source_date` from `sources[].date` (strict ISO, bounded by frontmatter date) with fallback to frontmatter `date`
- [x] Add unit tests in `tests/article-dataset.test.ts`

## Tests & Verification
- [x] Add unit/contract/E2E tests for identity, checkpoint repository, `waiting_for_image` cross-day resume, standalone batch midnight rollover, `run_publication_pipeline` wiring, `source_integrity`, and `EditorAgent` context/`_cache_revision`
- [x] Run backend gates: `black`, `isort`, `ruff`, `lint-imports`, `mypy`, `coverage_ratcheter.sh`, `weak-tests-check`, workflow/editorial/refinery suites (`919 passed`), `time_shift_plugin` (`206 passed`), `test-contracts` (`323 passed`), `test-boundaries` (`3 passed`), `quality_gate`
- [x] Run mutation testing on `publication_identity.py`: `81.6%` (`510` detected, `0` untested) >= `77%` floor
- [x] Run `python scripts/validate_plans_ledger.py` and `python scripts/check_doc_drift.py`
- [x] Run frontend gates: `prettier`, `eslint`, `typecheck`, `vitest` (`48 passed`), `check:contract-sync`, live `article-dataset.mjs` smoke on 68 posts
- [x] Run independent spec-vs-implementation review via subagent and resolve every finding
- [x] Record verification evidence in `plans/267/tests/results.md` and update `plans/README.md`

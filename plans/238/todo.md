# Plan 238 implementation

## Status

- [x] Diagnose run 241 from `workflow_runs` and `publication_attempts` (read-only on `news_v3.db`).
- [x] Create the isolated worktree from `origin/main` (rama `fix/publication-enrichment-contract`).
- [x] Add a red resume test with the primary-source resolver enabled; observe the four `extra_forbidden` errors.
- [x] Add `PIPELINE_ENRICHMENT_KEYS` and `split_pipeline_enrichment` to `contracts/adapters.py`.
- [x] Move `validate_collector_payload` to module level in `publication_pipeline.py`.
- [x] Make `_attach_primary_sources` comment and parity-test its keys.
- [x] Switch the three test stubs to the production validator.
- [x] Add `tests/unit/contracts/test_pipeline_enrichment_contract.py` (6 tests).
- [x] Focused tests: 179 passed (resume, evidence gate, refinery contract, contract suites).
- [x] Full unit suite (`make test` scope, 8 xdist workers): 4760 passed, 41 skipped, 0 failed.
- [x] Ruff lint and format on touched files (format drift in `refinery_engine.py` and `tests/test_refinery_contract_enforcement.py` is pre-existing on `origin/main`; not reformatted).
- [x] Commit on `fix/publication-enrichment-contract` with the plan index row.
- [x] PR #462 merged (`98b0d76f`) after CI; filelock audit unblocked by PR #463.
- [x] Deployed: `_deploy` checkout at 98b0d76f, service restarted 2026-12-06 14:47 -03.

# Plan 268 — Todo

- [x] Inspect DB runs 318–321, Stage 2/6 caches, `fact_check_correction.py`, `ai_editor.py`, `prompts.yaml`, `refinery_engine.py`, `serving/api.py`, and workflow run creation
- [x] Author `plans/268/spec.md`, `plans/268/todo.md`, and register Plan 268 in `plans/README.md`
- [x] Fix `fact_check_draft_grounding` (`still_asserted` -> `asserted_in_draft`) and harden `enrichment` + `fact_check_body_audit` prompts in `config/prompts.yaml`
- [x] Implement fail-closed deterministic phantom pruning (`mode="panel_prune"`) in `news_collector/components/editorial/fact_check_correction.py`
- [x] Wire `panel_prune` attestation/cache synchronization and `reference_date` body-audit threading in `news_collector/components/editorial/ai_editor.py`
- [x] Add `news_collector/observability/runtime_version.py` and wire `runtime_commit` into `/healthz`, `publication_run_workflow.py`, and `collection_run_workflow.py`
- [x] Persist `correction_record` in `editor_refinement` failure stage details in `news_collector/logic/workflows/refinery_engine.py`
- [x] Add comprehensive unit/regression tests covering all pillars
- [x] Run backend validation gates (`black`, `isort`, `ruff`, `lint-imports`, `docs-check`, `docs-review`, `plans-ledger-check`, `mypy`, `bandit`, D1 boundaries/contracts, `quality-gate`, frontend `check:contract-sync`, Plan 268 suite + full unit suite)
- [x] Run fresh subagent gap review against `plans/268/spec.md` and resolve all 3 P1 + 3 P2 findings
- [x] Record verification evidence in `plans/268/tests/results.md` and update `plans/README.md`
- [x] Verify live Stage 6 + `fact_check_draft_grounding` replay on Run 321 (`11383`), live `fact_check_canary.py`, and `deploy_runtime.py` dry-run
- [ ] Operator action (pending approval): commit/push Plan 268 (after `make inventory-refresh`), run `make deploy-runtime ARGS=--apply`, and optionally requeue `11383`, `11482`, `11146`

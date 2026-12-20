# Plan 268 — Root-Cause Hardening of Stage-6/7 Fact-Check Pipeline, Body-Audit False Positives, and Runtime Deploy Telemetry

- **Status:** DONE (pending commit/push/deploy approval; evidence in `plans/268/tests/results.md`)
- **Priority:** P0
- **Effort:** M
- **Depends on:** 205, 209, 242, 265, 266, 267

## Problem

Production publication runs **318, 319, 320, and 321** on 2026-12-19/20 (`ALERT-2026-12-19.json: "outcome": "no_pr"`) failed four consecutive candidate articles (`11332`, `11146`, `11482`, `11383`) with `editorial_fact_check_unpublishable`. Forensic inspection of `news_v3.db`, cached Stage 2/6 artifacts, and `main` revealed two coupled layers:

1. **Unobserved runtime drift (`_deploy` checkout stale):**
   - `noticiencias-admin.service` (`worker_pid=2043`) ran code predating Plan 266 (`b913decd`) and Plan 267 (`d03382d9`): `run_metadata["publication_date"]` was `None` across all four runs, and `editor_stage_6_enrichment` hit stale `cache_s4` in 1–2 ms on correction attempts 1 and 2 (`11383_stage4_enrichment...txt` kept its initial 23:13 mtime).
   - Neither `/healthz` nor `workflow_runs.run_metadata` recorded the running process's git commit SHA, making deploy drift invisible in the admin UI and run history.
   - Failed `editor_refinement` stage records omitted `correction_record`, hiding which Stage 7b path ran (`body_correction` vs `enrichment_regeneration` vs `panel_prune`).

2. **Four root-cause defects still present in `main`:**
   - **Broken schema instruction in `fact_check_draft_grounding` (`config/prompts.yaml`):** line 1528 contained a copy-paste leftover requiring `` `still_asserted` `` as a boolean right below a schema using `"asserted_in_draft"`. Emitting `still_asserted` causes `_parse_batch_bool_verdicts(..., "asserted_in_draft")` to return `None`, failing closed and defeating Plan 266's grounding guard.
   - **Structural Stage 6 `"uncertain"` strawman bias (`config/prompts.yaml`):** asking Stage 6 (`enrichment`) to assign `"confirmed"` vs `"uncertain"` incentivizes the model to fabricate categorical strawman claims (e.g. *"La energía oscura se está debilitando de forma comprobada"*) to populate `"uncertain"`, even though Stage 7 unconditionally overwrites every `status`.
   - **Wasteful and fragile Stage 7b recovery for verified-phantom panel claims (`fact_check_correction.py`, `ai_editor.py`):** when the draft body is clean (`real_pending == []`, `body_pending == []`, `audit_body` clean) and the independent verifier explicitly confirms `asserted_in_draft === False` for phantom Stage 6 labels while ≥ 2 verified non-disputed claims remain, Plan 266 still discards the entire Stage 6 output and re-runs Stage 6 + Stage 7 + Body Audit (3–6 extra LLM calls), risking fresh strawman failures on retry.
   - **Body-audit false positives (`config/prompts.yaml`, `ai_editor.py`):**
     - `_audit_body_claims` did not provide the editorial reference date (`override_date`), causing the verifier to flag ESO's own `18 de Diciembre de 2026` press-release date as `[chronology/evidence_detail]` (Run 320, `11482`).
     - `fact_check_body_audit` lacked an explicit exclusion for equivalent numeric approximations (e.g. *"20 000"* vs *"unos 20 000"*, Run 318, `11332`).

## Goals & Acceptance Criteria

1. **Prompt & contract fixes (`config/prompts.yaml`):**
   - Fix `fact_check_draft_grounding.system` to reference `asserted_in_draft` (never `still_asserted`) and remove duplicate trailing instructions.
   - Strengthen `enrichment.system` so Stage 6 extracts only assertions explicitly affirmed by the article, never fabricates `"uncertain"` strawmen for balance (Stage 7 owns final verification status; open limits go strictly to `open_questions`), and includes a concrete 3-sigma/unconfirmed discovery anti-example.
   - Strengthen `fact_check_body_audit.system` to exclude source-native publication dates consistent with the provided editorial reference date and non-contradictory approximate-number paraphrases from `major`/`critical` findings.
2. **Fail-closed deterministic phantom pruning in Stage 7b (`fact_check_correction.py`, `ai_editor.py`):**
   - Add pure helper `_prune_verified_phantom_claims` and `MIN_PRUNED_FACT_CHECK_CLAIMS = 2` in `fact_check_correction.py`.
   - When `real_pending` is empty, `body_pending` is empty, `history` is empty, `body_audit_clean` is `True` (initial `body_audit.status != "unverified"`), `phantom_pending` is non-empty, `verification_complete()` is `True` (or `None`), every non-phantom item has a valid non-disputed status (`confirmed`/`uncertain`), and ≥ `max(1, min_pruned_claims)` verified claims remain after removing `phantom_pending`, prune the phantom labels on a new `DerivedArticle` copy, record `mode="panel_prune"` and `pruned_panel_claims`, and return `corrected` without re-running Stage 6/7/Body Audit.
   - When fewer than `min_pruned_claims` survive, any non-phantom item is malformed/disputed/unrecognized, `body_audit_clean` is `False`, or `verification_complete()` is `False`, fall back to the existing `enrichment_regeneration` path (preserving full Plan 266 backwards compatibility and fail-closed semantics).
   - In `ai_editor.py`, when `pruned_panel_claims` is set on `correction.record`: synchronize `last_source_support_verdict` (`claims_total` and `claims_checked` updated to the surviving count only when previously `reviewed` with strict non-bool `int` counts `checked == total >= len(verified) > 0`), atomically persist the pruned enrichment dict to `cache_s4`, and skip rewriting `cache_s2` / unlinking `cache_s2_5` whenever `final_content` did not change.
3. **Body-audit reference date (`ai_editor.py`):**
   - Thread `reference_date=override_date` into `_audit_body_claims` (both initial Stage 7 and Stage 7b post-correction) so the verifier evaluates chronology against the explicit editorial date without reading runtime clocks inside policy modules.
4. **Runtime commit telemetry & rejection traces (`runtime_version.py`, `serving/api.py`, `publication_run_workflow.py`, `collection_run_workflow.py`, `refinery_engine.py`):**
   - Add a pure-filesystem, zero-subprocess, cached helper `news_collector/observability/runtime_version.py` (`get_runtime_commit()`) that resolves the checked-out commit SHA once per process from `.git/HEAD` (supporting branches, detached HEAD, packed-refs, and gitdir worktrees; returns `None` cleanly if `.git` is absent).
   - Expose `"runtime_commit"` in `GET /healthz` and stamp `"runtime_commit"` into `WorkflowRun.run_metadata` on collection and publication run starts.
   - Include `correction_record` (when present on `GeneratedArticleValidationError`) in `RefineryEngine`'s `editor_refinement` failure stage details.
5. **Operational rollout:**
   - Run `make deploy-runtime` (dry-run) and guide/execute `--apply` once verified and approved.

## Verification

- **Unit & contract tests:**
  - `tests/unit/editorial/test_fact_check_correction.py`: phantom pruning with ≥ 2 surviving verified claims (zero `regenerate_enrichment`/`verify`/`correct`/`severity` calls, `mode="panel_prune"`, `pruned_panel_claims` recorded); fallback to `enrichment_regeneration` when < 2 claims survive; fail-closed skip of pruning when `verification_complete()` returns `(False, ...)`; no pruning when `body_pending` or `real_pending` is non-empty.
  - `tests/unit/editorial/test_fact_check_verification.py`: end-to-end `EditorAgent.process_article` Run-321 regression (2 confirmed + 2 phantom strawman claims → deterministic `panel_prune`, healed `cache_s4`, sealed `reviewed` attestation passing `evaluate_fact_check_attestation`); prompt contract assertion confirming `still_asserted` does not appear in `fact_check_draft_grounding` and reference date is injected into `_audit_body_claims`.
  - `tests/unit/observability/test_runtime_version.py`: branch ref, detached HEAD, packed-refs, worktree `.git` file, and missing `.git` handling.
  - `tests/test_serving_api.py` / workflow tests: `/healthz` exposes `runtime_commit`; publication & collection `WorkflowRun.run_metadata` record `runtime_commit`; `RefineryEngine` persists `correction_record` on `editor_refinement` failure.
- **Repository gates:**
  - `make lint`, `make type`, `make test`, `make test-contracts`, `make test-boundaries`, `make quality-gate`, `make lint-imports`, `make docs-check`, `make plans-ledger-check`, `make inventory-check`.
  - Fresh subagent spec/implementation gap review (`docs/AGENTS.md §0.1(d)`).
  - Live verification (`docs/AGENTS.md §5.1`): `make llm-canary ARGS="--require-keys"` / `scripts/fact_check_canary.py` and `make deploy-runtime` dry-run/apply as approved.

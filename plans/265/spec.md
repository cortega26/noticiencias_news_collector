# Plan 265 — Fact-Checking Stage Hardening, Body Claim Audit, and Observability

- **Status:** DONE (pending commit/push approval; evidence in `plans/265/tests/results.md`)
- **Priority:** P0
- **Effort:** L
- **Depends on:** 205, 206, 209, 211, 212, 226, 230, 260, 261, 262

## Problem

Deep code audit of the editorial fact-checking pipeline (`EditorAgent` Stages 6, 6b, 6c, 7, 7b, `editorial_publication_artifact.py`, `EditorialDraft`, `RefineryEngine`, `quote_fidelity.py`, `source_integrity.py`, and `config/prompts.yaml`) surfaced 12 concrete defects across fail-closed safety, semantic coverage, multi-source handling, provider routing, and observability:

1. **P0-1 (Plan 209 open):** Verifier infrastructure errors, malformed/partial JSON responses, missing prompt configs, or empty sources silently downgrade claims to `uncertain` and publish instead of blocking (`editorial_fact_check_unverified`). Worse: in Stage 7b (`run_fact_check_correction`), a failed post-correction `verify` yields zero `disputed` claims and declares `decision="corrected"`. In addition, `EditorialDraft` carries no typed verification attestation for resumed `waiting_for_image` checkpoints, and upstream `raw_text["fact_check"]` overrides can replace the field after verification.
2. **P0-2 (Plan 212 Phase 4):** Stage 6 samples only 4,000 chars of the drafted body (cutting the middle of 700–1,100-word articles) and Stage 7 only verifies the 1–6 short `fact_check` panel labels Stage 6 chose — leaving body-only hallucinations, causal overclaims, mouse-to-human leaps, wrong attributions/dates, and Wave 2/3 fields (`known_points`, `evidence_detail`, `summary_points`) unverified by the independent model.
3. **P0-3:** Stage 7b correction rewrites skip Stage 6b (`evidence_repair`) and Stage 6c (`quote_fidelity`), allowing a correction rewrite to introduce fabricated direct quotes or unsupported specifics.
4. **P1-1:** `is_summary` still checks raw `content_mode` even after Plans 260/261 hydrated full text (`source_full_text` or full primary papers), telling the verifier to be overly conservative; `_source_for_verification` naively slices across primary/secondary blocks above 40k chars; and Stage 7 prompts lack the Plan 261 hierarchy rule (primary source overrides secondary coverage).
5. **P1-2:** `quote_fidelity.py` caps evidence at 24k chars (below Stage 7's 40k cap), does not escape delimiters or use `<<...>>` untrusted blocks, and `EditorAgent` calls `extract_quotes` twice.
6. **P1-3:** No provenance is recorded for which provider/model actually answered `_send_fact_check_prompt`; `_draft_settings()` hashes only the Ollama `fact_check_model` tag instead of the effective `fact_check` provider chain (so changing cloud verifier models does not invalidate checkpoints); and large hydrated sources routinely exceed Groq's 8k TPM cap.
7. **P1-4:** Stage 7b's residual check runs N sequential LLM calls over body-only text without verifier `reason` and without checking headlines/frontmatter; severity judgement checks only `direct` and `excerpt` (omitting `question` and `benefit`).
8. **P1-5:** `RefineryEngine` never records a structured `fact_check` or `quote_fidelity` stage in `publication_attempts/*.json` (leaving `/quality` blind to verification outcomes).
9. **P2-1..P2-4:** Verifier lacks internal Chain-of-Evidence (`evidence_quote`) and explicit `disputed` rules for species/causal/preprint inflation; duplicate labels collide in `last_fact_check_reasons`; `downgrade_unattributed_certainty` can over-downgrade already-attributed/scoped claims; and there is no golden adversarial fact-check eval corpus/canary.

## Goals & Acceptance Criteria

- **Phase 1 (P0 Fail-Closed & Plan 209 Closure):**
  - Pure policy module `news_collector/editorial/fact_check_policy.py` with `FactCheckAttestation`, `compute_fact_check_claims_hash`, `evaluate_fact_check_attestation`, `effective_is_summary`, and `budget_verification_source`.
  - Any unverified/partial/failed Stage 7 or post-correction Stage 7b check blocks publication with retryable `editorial_fact_check_unverified` (never marks the article permanently `rejected`).
  - Complete verification with `uncertain` claims continues to publish normally.
  - `EditorialDraft` seals `fact_check_attestation`; `prepare_editorial_draft`, `assemble_editorial_draft`, and `RefineryEngine._enforce_publication_gates` enforce attestation parity across both fresh and resumed `waiting_for_image` paths.
  - Upstream `raw_text["fact_check"]` manual overrides are explicitly attested as `manual_override` when valid and never silently bypass empty/broken verification.
  - Stage 7b re-runs Stage 6b (`evidence_repair`) and Stage 6c (`quote_fidelity`) after any correction rewrite.
- **Phase 2 (P0/P1 Body Claim Audit & Multi-Source Hierarchy):**
  - Pure policy module `news_collector/editorial/body_claim_audit.py` + `fact_check_body_audit` prompt in `config/prompts.yaml` auditing full body + headlines + `summary_points` + `known_points` + `evidence_detail` + `open_questions` for material contradictions (`critical`/`major` feed into Stage 7b correction; `minor` recorded as review notes).
  - Stage 6 enrichment reads up to 16,000 chars of the drafted article instead of 4,000 chars.
  - Effective `is_summary` accounts for hydrated full text; source budgeting preserves primary & hydrated text before trimming secondary corroborating text.
  - Prompts (`fact_check_verification`, `fact_check_severity`, `fact_check_correction`, `fact_check_residual`) encode primary-over-secondary hierarchy, Chain-of-Evidence (`evidence_quote`, kept internal), explicit `disputed` criteria for species/causal/preprint inflation, and batched residual checks over body + frontmatter.
- **Phase 3 (P1/P2 Quote Fidelity, Provider Routing & Observability):**
  - `quote_fidelity.py` raised to 40k evidence cap with uniform escaped `<<...>>` delimiters and single `extract_quotes` pass.
  - `FallbackProvider` exposes last-used provider/model provenance; `EditorAgent` records `provider`, `model`, and `independent_from_drafter`; large payloads above Groq's safe char budget skip low-TPM providers cleanly when independent alternatives exist; `RefineryEngine._draft_settings()` includes the effective `fact_check` provider chain.
  - `RefineryEngine._record_advisory_stages` records structured `fact_check` and `quote_fidelity` stages in `publication_attempts/*.json`.
  - `downgrade_unattributed_certainty` respects explicit attribution/scope qualifiers while still downgrading unattributed categorical claims.
- **Phase 4 (P2 Golden Corpus, Canary & Docs):**
  - Golden adversarial corpus `tests/data/fact_check_eval/cases.jsonl` and opt-in `scripts/fact_check_canary.py` evaluating real verifier precision/recall/latency.
  - Active docs (`docs/PRODUCT_FLOW.md`, `docs/PIPELINE_CONTRACTS.md`, `docs/ARCHITECTURE.md`, `scripts/README.md`) and plan ledgers (`plans/README.md`, `plans/209/spec.md`, `plans/212/spec.md`) updated in sync.
  - Zero breaking changes to the sealed frontend `fact_check: [{label, status}]` contract.

## Verification

- Unit tests: `test_fact_check_policy.py`, `test_body_claim_audit.py`, expanded `test_fact_check_verification.py`, `test_fact_check_correction.py`, `test_quote_fidelity.py`, `test_source_integrity.py`, `test_editorial_draft.py`, `test_editorial_publication_artifact.py`, `test_refinery_engine.py`.
- Gates: `make lint`, `make type`, `make test`, `make test-contracts`, `make test-boundaries`, `make quality-gate`, `make lint-imports`, `make docs-check`, `make plans-ledger-check`, `make inventory-check`, frontend `npm run check:contract-sync`.
- Mutation testing: add `fact_check_policy.py` and `body_claim_audit.py` to `[tool.mutmut]` / `[tool.mutation.floors]` and run `make mutation`.
- Real-run evidence (`docs/AGENTS.md §5.1`): `make llm-canary ARGS="--require-keys"` and `python scripts/fact_check_canary.py --require-keys` recorded in `plans/265/tests/results.md`.

# Plan 266 — Grounding Disputed `fact_check` Panel Claims, Stage-6 Cache Bypass, and Verifier Token Budget

- **Status:** DONE (pending commit/push approval; evidence in `plans/266/tests/results.md`)
- **Priority:** P0
- **Effort:** M
- **Depends on:** 205, 209, 265

## Problem

Production publication failure **Ejecución 300** (article `11021`, *The Conversation* — human evolution 2026) and prior failure **Ejecución 296** (article `10767`, *Ars Technica* — TRAPPIST-1) exposed four coupled defects in the Stage 6 → Stage 7 → Stage 7b fact-checking pipeline:

1. **Inverted/strawman `fact_check` claims emitted by Stage 6 (`enrichment`):**
   - Both articles were faithful to their sources and explicitly hedged conclusions (e.g. *"compartir una secuencia de proteínas sugiere un cruce, pero un solo diente aún no basta para confirmar cómo interactuaron"* and *"la presencia simultánea de estos gases no constituye prueba definitiva de vida"*).
   - Stage 6 (`gemini-3.8-flash`) converted those limitations into categorical positive strawmen (*"confirman de forma concluyente..."* / *"garantiza de forma concluyente..."*) tagged `"status": "uncertain"`.
   - `config/prompts.yaml` (`enrichment`) previously forbade inverting caveats *"para marcarla disputed"*, but did not forbid inverting them *"para marcarla uncertain"* and instructed the model to use `"uncertain"` for *"limitaciones no resueltas"*.
2. **Stage 7b treats ungrounded `fact_check` panel claims as errors in the article body/headline:**
   - Stage 7 (`_verify_fact_check_claims`) compares each `fact_check` label against the source without verifying whether the article draft actually asserts that label.
   - `run_fact_check_correction` immediately feeds every `disputed` panel claim into `judge_severity` (causing Run 296 to be permanently rejected as `headline_affected=True` for a claim the article explicitly denied) and `_correct_disputed_claims` (causing Run 300 to ask the drafter to remove a claim the body never made).
3. **Stage 7b `rederive` hits stale Stage 6 enrichment cache (`cache_s4`) when the body hash is unchanged:**
   - Because article `11021`'s body was already accurate, `_correct_disputed_claims` returned the exact same body (`editorial_text_sha256[:24] == 3934f45c08d6783e1f1eaf9d`).
   - `_derive_publishable` hit `cache_s4`, reloading the exact same poisoned `fact_check` list on Attempts 1 and 2, guaranteeing an infinite no-op loop and permanent `editorial_fact_check_unpublishable` rejection after 5m19s.
4. **`gemini-4-neon` (`thinking_level = "MEDIUM"`) truncated JSON on 2/6 `fact_check` calls (33% `invalid_json`) under `max_tokens = 4096`:**
   - Gemini counts thinking tokens and output tokens together against `maxOutputTokens`. Large `fact_check_body_audit` prompts exhausted 4,096 tokens during thinking, emitting empty or mid-object truncated JSON without logging `finishReason` / `usageMetadata`.
   - `audience` (`gemini-4-neon`, `max_tokens = 4096`) also truncated JSON in logs on 2026-12-15.

## Goals & Acceptance Criteria

1. **Prompt hardening (`config/prompts.yaml`):**
   - `enrichment.system`: explicitly forbid inverting caveats/limitations into categorical positive claims for `"uncertain"` as well as `"disputed"`, with a concrete bad-vs-good example, and direct pure limitations to `open_questions`.
   - `fact_check_draft_grounding.system`: new independent-verifier prompt that checks whether the current draft (body + headlines + metadata excluding `fact_check`) actually asserts each disputed `fact_check` panel label.
2. **Pure Stage 7b policy (`news_collector/components/editorial/fact_check_correction.py`):**
   - Add optional hooks `draft_grounding_check` and `regenerate_enrichment` to `FactCheckCorrectionHooks` (fully backwards-compatible when `None`).
   - Before calling `judge_severity` or `correct`, check panel-only `disputed` claims (not already reported by `audit_body` or `history`) via `draft_grounding_check`.
   - **Fail closed:** `True` or `None` (inconclusive/error) stays in `real_disputed`; only explicit `False` from the independent verifier classifies a label as an ungrounded Stage-6 extraction artifact (`phantom_disputed`).
   - Only `real_disputed` claims reach `judge_severity` and `correct`.
   - When `real_disputed` is empty and only `phantom_disputed` remain, regenerate Stage 6 enrichment (bounded by `max_corrections`), re-run full Stage 7 verification + `verification_complete` + `audit_body` + `residual_check`; if Stage 6 still emits ungrounded panel labels after `max_corrections`, fail retryably (`UNDECIDED_ERROR_CODE`) instead of permanently blacklisting an accurate article.
   - Record `ungrounded_panel_claims` and attempt `mode` (`"body_correction"` vs `"enrichment_regeneration"`) in `correction.record`.
3. **Editor wiring & cache healing (`news_collector/components/editorial/ai_editor.py`):**
   - Add `bypass_enrichment_cache` and `avoid_claims` support to `_derive_publishable` / `_generate_enrichment_fields`, plus `_regenerate_enrichment_only` that refreshes Stage 6 and atomically overwrites `cache_s4`.
   - Wire `draft_grounding_check` (using independent verifier + `fact_check_draft_grounding`), `regenerate_enrichment`, and cache-bypassing `rederive` into `FactCheckCorrectionHooks`.
4. **Gemini token budget & diagnostics (`config.toml`, `news_collector/infrastructure/llm/gemini_provider.py`):**
   - Raise `[gemini.purposes.fact_check].max_tokens` from `4096` to `16384` and `[gemini.purposes.audience].max_tokens` from `4096` to `8192`.
   - Log `finishReason` and `usageMetadata` in `GeminiProvider` when `finishReason == "MAX_TOKENS"`.
5. **Source-footer & URL hygiene uncovered during live 3-article publication (`markdown_validation.py`, `substance_gate.py`, `grounding.py`, `ai_editor.py`):**
   - Strip LLM-appended `Fuente:` / `**Fuente:**` Markdown-link footers and their preceding `---` horizontal rule in `_repair_output`, `_extract_publishable_body`, `_strip_scaffolding`, and `extract_claim_segments` so trailing dividers cannot trigger false `editorial_body_truncated` rejections (Run 301/305).
   - Mask `https?://...` URLs with equal-length spaces inside `grounding._check_numbers` (while preserving DOI verification in `evidence_gate.py`) so numeric article IDs in source URLs (e.g. `/article/2600718-...`) never trigger false `editorial_unsupported_specifics` blocks (Run 304).

## Verification

- Unit tests:
  - `tests/unit/editorial/test_fact_check_correction.py`: phantom-only recovery without calling `judge_severity` or `correct`, mixed real+phantom separation, fail-closed on `None`/exception in `draft_grounding_check`, exhausted phantom retries yielding retryable `UNDECIDED_ERROR_CODE`.
  - `tests/unit/editorial/test_fact_check_verification.py`: Stage 6 cache bypass during Stage 7b correction when body hash is unchanged, Run-300/Run-296 regression where strawman `fact_check` label triggers Stage 6 regeneration with `avoid_claims` feedback and publishes with sealed attestation, and prompt contract checks.
  - `tests/unit/infrastructure/llm/test_gemini_provider_coverage.py`: `MAX_TOKENS` warning logging with `finishReason` and `usageMetadata`.
- Static & repo gates: `make lint`, `make type`, `make test`, `make test-contracts`, `make test-boundaries`, `make quality-gate`, `make lint-imports`, `make config-docs-check`, `make docs-check`, `make plans-ledger-check`, `make inventory-check`, frontend `npm run check:contract-sync`.
- Live verification (`docs/AGENTS.md §5.1`):
  - `make llm-canary ARGS="--require-keys"`
  - `python scripts/fact_check_canary.py --require-keys`
  - Publish 3 random highly-rated candidate articles through the real publication pipeline and audit `collector.log`, `workflow_runs`, `publication_attempts/*.json`, and LLM run reports for errors or undesired behaviors.

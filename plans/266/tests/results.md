# Plan 266 — Verification & Live Publication Evidence

Date: 2026-12-16
Scope: Backend editorial fact-checking, Stage 6/7/7b grounding & cache healing, Gemini verifier token budget, source-footer/URL grounding hygiene (`noticiencias_news_collector`), and cross-repo contract parity (`noticiencias`).

## 1. Root Cause Summary (Ejecución 300 / Article `11021` & Ejecución 296 / Article `10767`)

1. **Inverted Stage-6 `fact_check` strawman claims:** `gemini-3.8-flash` converted explicit article caveats/limitations (*"aún no basta para confirmar cómo interactuaron"*, *"no constituye prueba definitiva de vida"*) into categorical positive claims (*"...confirman de forma concluyente..."*, *"...garantiza de forma concluyente..."*) tagged `"uncertain"`. Stage 7 compared those literal labels against the source and marked them `"disputed"`.
2. **Missing draft grounding check in Stage 7b:** `run_fact_check_correction` treated every `disputed` `fact_check` panel label as an error in the article body/headline — causing Run 296 to be permanently rejected on `judge_severity` (`headline_affected=True`) and Run 300 to run `_correct_disputed_claims` against a body that never made the claim.
3. **Stale Stage-6 enrichment cache (`cache_s4`) during Stage 7b rederivation:** Because article `11021`'s body was already accurate, `_correct_disputed_claims` returned the exact same body (`editorial_text_sha256[:24] == 3934f45c08d6783e1f1eaf9d`), hitting `cache_s4` on Attempts 1 & 2 and reloading the exact same poisoned `fact_check` list until `editorial_fact_check_unpublishable`.
4. **Gemini `MAX_TOKENS` JSON truncation:** `[gemini.purposes.fact_check]` (`gemini-4-neon`, `thinking_level = "MEDIUM"`, `max_tokens = 4096`) truncated JSON on 2/6 calls (33% `invalid_json`) in Run 300 because thinking + output tokens share `maxOutputTokens`.
5. **Live-discovered hygiene defects (Runs 301/304/305 on article `8636`):**
   - `EditorAgent._repair_output` only stripped bare `Fuente: https://...` footers, leaving Markdown-link footers + preceding `---` dividers (`---\nFuente: [New Scientist](...)`) which caused false `editorial_body_truncated` rejections in `markdown_validation.py`, `substance_gate.py`, and frontend `check:content-quality`.
   - `grounding._check_numbers` did not mask URLs or strip `Fuente:` footers/HTML comments, flagging article `8636`'s own source URL ID (`2600718`) as an unsupported figure (`editorial_unsupported_specifics`).

## 2. Static, Architectural, Contract & Unit Gates

| Check | Result |
|---|---|
| `black --check .` | PASS (821 files unchanged) |
| `isort --check-only` | PASS |
| `ruff check .` | PASS (`All checks passed!`, all functions ≤ C901 complexity 10) |
| `mypy` (`MYPY_TARGETS` + `fact_check_correction.py`, `gemini_provider.py`, `markdown_validation.py`, `substance_gate.py`, `grounding.py`) | PASS (0 issues) |
| `lint-imports` | PASS (`1 kept, 0 broken`) |
| `scripts/check_doc_drift.py` | PASS (15 docs checked) |
| `scripts/validate_plans_ledger.py` | PASS |
| `config-docs-check` (`docs/config_fields.md`) | PASS (0 diff) |
| `scripts/quality_gate.py` | PASS (`01_frog`, `02_printing`, `03_battery`) |
| `scripts/test_suite_audit.py` | PASS (`32 <= 36` baseline) |
| D1 Contracts (`pytest -c tools/ci/pytest_contracts.toml`) | PASS (`323 passed`, 91.85% coverage) |
| D1 Boundaries (`test_d1_pipeline_boundaries.py`) | PASS (`3 passed`) |
| Plan 266 targeted unit battery (`fact_check_correction`, `fact_check_verification`, `fact_check_policy`, `body_claim_audit`, `fact_check_provider_chain`, `gemini_provider_coverage`, `gemini_purpose_routing`, `fact_check_engine_wiring`, `generated_article_guardrails`, `substance_gate`, `grounding`, `evidence_gate`, `evidence_repair`, `grounding_shapes`) | PASS (all green) |
| Frontend `npm run check:contract-sync` | PASS (6/6 invariants) |

## 3. Live Canary Evidence (`docs/AGENTS.md §5.1`)

- `scripts/llm_canary.py --items 3 --require-keys`: **`CANARY OK: 3/3 items by LLM (100%) in 0.9s`**
- `scripts/fact_check_canary.py --require-keys`: **EXIT 0** — `10/10` exact claim matches, `1.0` disputed recall, `0` false disputed, `3/3` body audit accuracy, `0` unverified calls, `3.11s` avg latency (`groq: 7`, `gemini-4-neon: 5`, `0` `invalid_json`).
- Live `EditorAgent._claims_asserted_in_draft_batch` against cached Ejecución 300 (`11021`) and Ejecución 296 (`10767`) artifacts:
  - `11021` strawman → `False`; real body claim → `True`.
  - `10767` strawman → `False`; real body claim → `True`.

## 4. Live 3-Article Random High-Rated Publication Audit

Randomly sampled 3 from 11 eligible high-rated (`final_score >= 0.84`) candidates in `data/exports/latest_articles.json`:

| Article ID | Source | Score | Run ID | Status | PR | Notes |
|---:|---|---:|---:|---|---|---|
| `10127` | Scientific American | 0.8479 | 302 | `succeeded` | [#523](https://github.com/cortega26/noticiencias/pull/523) | Plan 266 `draft_grounding_check` caught 2 Stage-6 strawman claims live, regenerated Stage 6 bypassing cache, `gemini-4-neon` 7/7 (100%, 0 `invalid_json`), Gemini Imagen autogen + resume + all frontend checks green. |
| `7983` | bioRxiv (preprint) | 0.8653 | 303 | `succeeded` | [#524](https://github.com/cortega26/noticiencias/pull/524) | Recovered cleanly from transient bioRxiv/DNS blip + Gemini 60s timeout on retry, `gemini-4-neon` 2/2 (100%), Gemini Imagen autogen + resume + all frontend checks green, Editorial Audit Epistemic Score **9.5**. |
| `8636` | New Scientist | 0.9097 | 306 | `succeeded` | [#525](https://github.com/cortega26/noticiencias/pull/525) | Runs 301/304/305 surfaced trailing `---\nFuente: [...]` divider truncation & URL numeric-ID grounding bugs; after fixing both, Run 306 passed with `0` grounding errors, `0` disputed claims, `gemini-4-neon` 3/3 (100%), and all frontend checks green. |

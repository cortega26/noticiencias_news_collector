# Plan 260 — Substance, Source-Quality, and Anti-Truncation Hardening

- **Date:** 2026-12-13
- **Status:** DONE
- **Risk class:** High (editorial policy, scoring, primary-source enrichment, publication gates, runtime config)
- **Motivation:** Forensic audit of the December 2026 published catalog revealed that 11 of the last 18 posts (and 4 of 5 in December) were single-source `bioRxiv` RSS abstracts, several of them visibly truncated mid-section (`263w`, `441w`, `19w` closing section) even after passing the 10-phase pipeline.

## 1. Goals & Acceptance Criteria

1. **Eliminate silent post-critic truncation (`ai_editor.py:_repair_output`).**
   - Remove the `max_chars = int(input_len * 1.8)` deterministic character-slice guillotine that ran in Stage 5 *after* Stage 3 and Stage 4 critics had approved the body.
   - Replace it with an explicit runaway-output guard (`MAX_GENERATED_BODY_CHARS = 20_000`) that raises `GeneratedArticleValidationError(..., error_code="editorial_body_runaway")` instead of silently slicing off closing sections.
2. **Enforce real publication substance and structural completeness (`news_collector/editorial/substance_gate.py` + `ai_editor.py` + `refinery_engine.py`).**
   - Pure policy module `news_collector/editorial/substance_gate.py` (no I/O, no DB, LAW-B3/LAW-B4):
     - `evaluate_source_substance(article)`: blocks candidates before LLM work when total available evidence (`content` + `primary_evidence`) is `< 1,800` chars for `summary_only` / `summary_fallback` modes or `< 1,200` chars for `full_text` modes (thin RSS teasers/abstracts cannot produce substantive journalism).
     - `evaluate_article_substance(markdown)`: blocks any publication draft that has `< 480` narrative words, `< 2` `##` sections, any `##` section with `< 45` narrative words (catches amputated closings like the 19-word Dec 9 failure), or a body ending without valid terminal punctuation.
   - Wire both gates fail-closed into `RefineryEngine` (pre-editor hold before LLM calls and post-editor gate in `_enforce_publication_gates`).
   - Also add deterministic truncated-section (`< 25` narrative words under any non-code-fenced `##` heading) and missing-terminal-punctuation checks inside `validate_generated_article_markdown()` (preserving compatibility with the heading-less 90-word replay fixtures in `tests/data/editorial_eval/evidence/`).
3. **Make Stage 4 (Editorial Critic) actually block verified quality rejections (`ai_editor.py`).**
   - Preserve Plan 103 fail-open on infrastructure/unverified replies (`verification_status == "unverified"`).
   - When the Editorial Critic returns a **verified rejection** (`approved is False` and `verification_status != "unverified"`, including `recoverable=False` or exhausted repair retries), raise `GeneratedArticleValidationError(..., error_code="E_EDITORIAL_QUALITY")` instead of logging a warning and publishing anyway.
4. **Dismantle the accidental `bioRxiv` monopoly AND make scoring/ranking outlet-neutral (`config.toml`, `config_schema.py`, `audience_fit.py`, `audience_ranker.py`, `primary_source_resolver.py`, `cognitive_scorer.py`).**
   - Expand `[daily_publish].categories` in `config.toml` and `DailyPublishConfig.categories` default to include `popular_science`, `multidisciplinary`, and `space` alongside `medicine`, `biology`, `technology`, and `artificial_intelligence` so every science beat competes in daily selection.
   - **Outlet-neutral scoring & ranking:** every article must earn its rank strictly from its own **quality, recency, and audience interest** — never from publisher prestige, outlet history, or server name (veracity is enforced downstream by `PrimarySourceResolver` + fact-checking):
     - Set `source_credibility = 0.0` in `[scoring.weights]`, `[scoring.feature_weights]`, `WeightsConfig`, `FeatureWeightsConfig`, and `CognitiveScorer` defaults (redistributed to `content_quality`, `recency`/`freshness`, and `engagement_potential`).
     - In `CognitiveScorer._finalize_score()`, derive `final_source_cred` solely from article-level content credibility (`comp_credibility`), never from catalog `credibility_score`, and strip outlet/repository names from the scoring prompt.
     - In `audience_fit.py`, set `WEIGHTS = {"final_score": 0.45, "audience": 0.45, "demand": 0.10, "primary": 0.0}` and `PREPRINT_PENALTY = 0.0`, remove `fuente:` from `build_prompt()` so the Audience Judge is blind to outlet names, and keep only `SUMMARY_ONLY_PENALTY = 0.15` for incomplete summary-only items without full text.
   - Upgrade `primary_source_resolver.py` so `biorxiv.org` / `medrxiv.org` URLs fetch their `.full` HTML article text (bounded via `_safe_get_html` + `page_text`) and return it in `evidence` instead of short-circuiting with empty evidence on `self_primary`.
5. **Fix `CognitiveScorer` blindness to source depth and niche biomedical preprints (`news_collector/scoring/cognitive_scorer.py`).**
   - Expand the content excerpt sent to the scorer from `[:800]` to `[:2000]` chars and include `Source length: <N> chars | Mode: <content_mode>`.
   - Extend the low-relevance prompt rule (currently covering only niche CS `arXiv` preprints) to also penalize narrow preclinical/molecular `bioRxiv`/`medRxiv` preprints (rodents, single-receptor assays, in-vitro mechanisms without clear general-reader stakes) and thin `summary_only` abstracts.
   - Keep `[text_processing].min_content_length` at `500` in `config.toml` for RSS admission compatibility while enforcing the stricter editorial source depth floors (`1,200` chars `full_text` / `1,800` chars `summary_only`) at publication-pipeline entry in `substance_gate.py`.
6. **Keep cross-repo frontend validation fixture aligned (`news_collector/logic/workflows/frontend_publication_validation.py`).**
   - Upgrade `_FIXTURE_ARTICLE_BODY` to a structured multi-section smoke article (`>= 300` words) matching the hardened frontend `check:content-quality` gate.
7. **Live dry-run fixes (`ai_editor.py`, `substance_gate.py`, `scripts/ops/daily_publish.py`).**
   - Broaden `SOURCE_FOOTER_RE` / `_SOURCE_FOOTER_RE` and strip trailing bare `Fuente: https://...` footers in `_repair_output()` so clean prose is never falsely rejected as `editorial_body_truncated`.
   - Raise Stage 4 Editorial Critic source reference sample (`_format_editorial_source_reference`) from `12,000` to `48,000` chars so longform reporting isn't falsely accused of ungrounded citations from the second half of the source.
   - Raise `AudienceRanker` `max_tokens` in `scripts/ops/daily_publish.py` from `4096` to `8192` to prevent Gemini JSON truncation on 15-candidate shortlists.

## 2. Files to Change

- `news_collector/editorial/substance_gate.py` (new pure policy module)
- `news_collector/components/editorial/ai_editor.py` (remove `1.8x` hard-truncation, add runaway guard, add section-truncation + ending checks to `validate_generated_article_markdown`, make verified Editorial Critic rejection block with `E_EDITORIAL_QUALITY`)
- `news_collector/logic/workflows/refinery_engine.py` (wire pre-editor source substance gate and post-editor article substance gate)
- `news_collector/editorial/audience_fit.py` (add `PREPRINT_PENALTY`, `SUMMARY_ONLY_PENALTY`, tighten rubric)
- `news_collector/enrichment/audience_ranker.py` (exclude `PREPRINT_SOURCES` from `primary_likely` bonus, pass `is_preprint` / `is_summary_only` to `rank()`)
- `news_collector/enrichment/primary_source_resolver.py` (fetch `.full` HTML evidence for `biorxiv.org`/`medrxiv.org` self-primary URLs)
- `news_collector/scoring/cognitive_scorer.py` (send up to 2000 chars + source depth metadata, penalize niche biomedical preprints)
- `config.toml` + `noticiencias/config_schema.py` (expand `daily_publish.categories`)
- `news_collector/logic/workflows/frontend_publication_validation.py` (upgrade smoke fixture body for hardened frontend content-quality gate)
- `docs/PRODUCT_FLOW.md`, `docs/config_fields.md`, `plans/README.md` (docs follow code)
- Tests:
  - `tests/unit/editorial/test_substance_gate.py` (new)
  - `tests/unit/logic/workflows/test_substance_gate_wiring.py` (new)
  - `tests/conftest.py` (autouse test seam for `substance_gate` mirroring `_primary_source_gate_passes_by_default`)
  - Updates to `tests/unit/editorial/test_ai_editor_coverage.py`, `tests/unit/editorial/test_generated_article_guardrails.py`, `tests/unit/editorial/test_audience_fit.py`, `tests/unit/editorial/test_primary_sources.py`, `tests/unit/scoring/test_cognitive_scorer.py`

## 3. Verification

- Targeted unit tests for every new/modified invariant:
  - `.venv/bin/pytest --no-cov tests/unit/editorial/test_substance_gate.py tests/unit/logic/workflows/test_substance_gate_wiring.py tests/unit/editorial/test_generated_article_guardrails.py tests/unit/editorial/test_ai_editor_coverage.py tests/unit/editorial/test_audience_fit.py tests/unit/editorial/test_primary_sources.py tests/unit/scoring/test_cognitive_scorer.py tests/unit/scripts/test_daily_publish.py`
- Full collector gates:
  - `make lint`
  - `make config-validate`
  - `make config-docs-check`
  - `make test`
  - `make test-boundaries`
  - `make test-contracts`

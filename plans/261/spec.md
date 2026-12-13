# Plan 261 — Full-Text Source Hydration & Multi-Source Corroboration (Phase 3)

- **Date:** 2026-12-13
- **Status:** DONE
- **Risk class:** High (primary-source enrichment, pure editorial evidence assembly, DB read query, RefineryEngine wiring, editorial prompt)
- **Depends on:** Plan 260 (substance gates & outlet-neutral ranking)
- **Motivation:** Many high-value institutional and scientific feeds (`caltech_news`, `harvard_gazette`, `michigan_news`, `uw_news`, `uw_madison_news`, `microsoft_research`, `phys_org`, `medicalxpress`, `techxplore`, `sciencedaily_top`, `arxiv_ai`) ingest only RSS summaries (`summary_only`) during mass collection. Meanwhile, `PrimarySourceResolver` already fetches the source HTML at publication time and discards the article body, and `self_primary` short-circuits with empty evidence for non-bioRxiv institutional and arXiv URLs. In addition, the database already collects multiple outlets covering the same discovery, yet `EditorAgent` writes from only a single source.

## 1. Goals & Acceptance Criteria

1. **Full-text source hydration at publication time (`news_collector/enrichment/primary_source_resolver.py` + `news_collector/editorial/primary_sources.py`).**
   - When `resolve_primary_sources(source_url)` fetches a non-self-primary HTML page, extract `page_text(html, limit=12000)` from that same response (zero extra HTTP requests) and include a `{"url", "title", "text", "kind": "source_full_text"}` entry in `evidence` when `len(text) >= MIN_EVIDENCE_CHARS`.
   - Upgrade `_self_primary_evidence(source_url, get)` so ALL `self_primary` URLs hydrate full readable text:
     - `biorxiv.org` / `medrxiv.org` → `.full` HTML (Plan 260).
     - `arxiv.org/abs/<id>` or `/pdf/<id>` → try `https://arxiv.org/html/<id>` (arXiv native HTML5 full paper), falling back to `https://arxiv.org/abs/<id>`.
     - Institutional / research / first-party URLs (`caltech.edu`, `harvard.edu`, `umich.edu`, `washington.edu`, `wisc.edu`, `mit.edu`, `nasa.gov`, `esa.int`, etc.) → fetch `_page_details(source_url, get)` and return full readable text (`kind: "source_full_text"`).
   - Update `with_primary_evidence(content, evidence)` to:
     - Skip redundant `source_full_text` entries when `content` is already complete (`len(content) >= 1800` and `len(content) >= len(text) - 200`), while hydrating thin `summary_only` / `summary_fallback` inputs under the label `Texto completo del artículo fuente: <title> (<url>)`.
     - Label `kind == "corroborating"` entries clearly as `Cobertura adicional para contraste (fuente secundaria): <title> (<url>)`.
     - Raise `MAX_EVIDENCE_CHARS_TOTAL` from `14,000` to `22,000` (well within Stage 4 Editorial Critic's `48,000`-char reference window).
   - Preserve `PIPELINE_ENRICHMENT_KEYS` and `editorial_fingerprint` determinism unchanged (all hydrated and corroborating evidence lives inside `primary_evidence`).

2. **Pure multi-source corroboration policy (`news_collector/editorial/multi_source.py`).**
   - Strictly pure module (no network, no DB, no filesystem — LAW-B3, LAW-B4, `import-linter`).
   - `select_corroborating_sources(target, candidates, *, max_sources=2, max_chars_per_source=4000)`:
     - Excludes same article ID, same normalized URL, same host (requires distinct outlets/perspectives), and thin stubs (`len(content) < 600` chars).
     - Strict anti-contamination matching (defends against noisy DB clusters): accepts a sibling only when **either** (a) it shares a normalized DOI with `target`, **or** (b) its title + lead has high non-stopword lexical overlap with `target` (`>= 4` shared significant tokens and `overlap_coeff >= 0.45` or `jaccard >= 0.28`) within 14 days.
     - Deduplicates by host, sorts by `(shared_doi, overlap_score, content_length)` descending, trims on sentence boundaries, and returns bounded `kind: "corroborating"` evidence dicts.

3. **DB sibling lookup & `RefineryEngine` wiring (`article_repository.py`, `database.py`, `refinery_engine.py`).**
   - Add read-only `get_corroborating_candidates(article_id, *, window_days=7, limit=600)` to `ArticleRepository` and `DatabaseManager`.
   - Wire `_attach_corroborating_sources(article, run)` in `RefineryEngine.process_single_article()` right after `_attach_primary_sources` (fresh runs only, fail-open on minimal/mock DBs) to append verified corroborating sources into `article["primary_evidence"]` and record a `corroborating_sources` stage.

4. **Multi-source synthesis guidance in editorial prompt (`config/prompts.yaml`).**
   - Add concise guidance under `editor.system` (`## Valor editorial diferencial`) instructing the editor to synthesize and contrast figures, context, and limitations when `Cobertura adicional para contraste` is present, while keeping `Fuente primaria` authoritative over secondary coverage.

## 2. Files to Change

- `news_collector/editorial/multi_source.py` (new pure policy module)
- `news_collector/editorial/primary_sources.py` (kind-aware formatting & dedup in `with_primary_evidence`, raise `MAX_EVIDENCE_CHARS_TOTAL` to 22,000)
- `news_collector/enrichment/primary_source_resolver.py` (full-text hydration for non-self-primary HTML, arXiv `/html/`, and institutional `self_primary` URLs)
- `news_collector/storage/article_repository.py` + `news_collector/storage/database.py` (`get_corroborating_candidates`)
- `news_collector/logic/workflows/refinery_engine.py` (`_attach_corroborating_sources`)
- `config/prompts.yaml` (multi-source synthesis note in `editor.system`)
- `docs/PRODUCT_FLOW.md`, `plans/README.md`, `audit/00_inventory.json` (docs & inventory follow code)
- Tests:
  - `tests/unit/editorial/test_multi_source.py` (new)
  - `tests/unit/editorial/test_primary_sources.py` (full-text hydration, arXiv `/html/`, institutional `self_primary`, kind-aware `with_primary_evidence`)
  - `tests/unit/logic/workflows/test_substance_gate_wiring.py` (end-to-end hydration + corroboration wiring into `RefineryEngine`)

## 3. Verification

- Unit, contract, boundary, and cross-repo tests:
  - `.venv/bin/pytest --no-cov tests/unit/editorial/test_multi_source.py tests/unit/editorial/test_primary_sources.py tests/unit/editorial/test_substance_gate.py tests/unit/logic/workflows/test_substance_gate_wiring.py tests/unit/contracts/test_pipeline_enrichment_contract.py tests/unit/system/test_d1_pipeline_boundaries.py tests/e2e_cross_repo/test_frontend_publication_validation.py`
- Full collector gates (`ruff`, `black`, `isort`, `mypy`, `lint-imports`, `validate_plans_ledger`, `check_doc_drift`, `config-validate`, `weak-tests-check`, `inventory-check`, `test-contracts`)
- Live read-only verification on real `summary_only` institutional/science articles and real multi-source clusters in `data/news_v3.db`.

# Plan 273 — OpenAlex LATAM Open-Access Collector, Pre-Scoring DOI Deduplication & Portfolio Category Diversity Cap

- **Status:** DONE
- **Priority:** P1
- **Effort:** M
- **Depends on:** 068, 252, 271, 272

## Problem

After Plan 271 (bilingual/LLM category routing) and Plan 272 (RSS catalog hygiene + multilingual expansion), three structural opportunities remain to maximize scientific quality, regional LATAM coverage, and pipeline efficiency at zero API cost:

1. **Zero structured open-access primary-paper ingestion for LATAM science:** Institutional RSS feeds in Latin America are frequently brittle or offline (e.g., CONICET HTTP 410, CSIC HTTP 404). OpenAlex provides a free, structured REST API (`https://api.openalex.org/works`) with full open-access metadata, reconstructed abstracts (`abstract_inverted_index`), DOIs, journals, and institution country filters (`CL|AR|MX|CO|BR|PE|UY|EC`) across high-impact peer-reviewed journals without web scraping or paywalls.
2. **Duplicate studies burn redundant LLM scoring calls:** `ArticleRepository.save_article` and `save_articles_bulk` currently deduplicate by canonical URL and normalized text `content_hash`, but not by canonical study DOI. When the same peer-reviewed study arrives from multiple outlets (e.g., `openalex_latam_oa`, `plos_medicine`, `medrxiv`, `medicalxpress`, `phys_org`, `scitechdaily`) with distinct URLs and headlines, each copy enters the `pending` queue and consumes separate `cognitive_scorer` LLM calls.
3. **Shortlist diversity caps ignore scientific categories:** `rerank_articles` (`news_collector/reranker/reranker.py`) enforces `source_cap_percentage` and `topic_cap_percentage`, but does not cap concentration in a single editorial/scientific category (`category_cap_percentage`). Even when articles come from different sources, a single discipline (e.g., `technology` / `artificial_intelligence`) can still dominate the top shortlist in `get_top_articles` and `export_latest_articles`.

## Goals & Acceptance Criteria

- **Pillar 1 — OpenAlex LATAM Open-Access Collector (`news_collector/collectors/openalex_collector.py`):**
  - Pure, unit-testable helpers: `reconstruct_abstract`, `normalize_openalex_doi`, `map_openalex_category`, `build_openalex_query_params` (with strict `from_publication_date` + `to_publication_date` bounds preventing future-dated journal issues, `is_oa:true`, `has_abstract:true`, `has_doi:true`, `primary_location.source.type:journal`, and optional `OPENALEX_API_KEY` env support), and `work_to_collector_article`.
  - Register `collector_type: openalex` in `base_collector.create_collector` and `CollectorDispatcher._KNOWN_COLLECTOR_TYPES` / `__init__`.
  - Add `openalex_latam_oa` to `news_collector/config/sources.yaml` (`tier: C`, `crawl_interval_seconds: 21600`, `content_mode: full_text`, `enrichment_strategy: scholarly`, `headless_enabled: false`) passing `validate_source_catalog`, `collect_source_strategy_audit`, and `tests/test_config_guardrails.py`.
- **Pillar 2 — Pre-Scoring DOI Deduplication (`news_collector/storage/article_repository.py`):**
  - Pure DOI normalization/extraction helper (`_extract_normalized_doi`) reusing `news_collector.editorial.primary_sources.doi_of` on `doi`, `url`, `summary`, and `content`, storing canonical lowercase DOI on `Article.doi`.
  - Enforce DOI deduplication in `save_article()` (case-insensitive DB lookup) and `save_articles_bulk()` (both in-batch `_dedupe_prepared_rows` and DB `_filter_existing_articles`), so duplicate coverage of the same DOI never enters the LLM scoring queue.
- **Pillar 3 — Portfolio Category Diversity Cap (`news_collector/reranker/reranker.py`, `news_collector/system/reporting.py`, `config.toml`, `noticiencias/config_schema.py`):**
  - Add optional backwards-compatible `category_cap_percentage: float | None = None` to `rerank_articles` enforcing `max(1, int(limit * category_cap_percentage))` per normalized category while preserving existing callers/tests.
  - Wire `scoring_config.get("category_cap_percentage")` in `reporting.get_top_articles` (bypassed when filtering by a single explicit `category`) and `reporting.export_latest_articles`.
  - Add `category_cap_percentage: float = Field(default=0.35, ge=0.0, le=1.0)` in `noticiencias/config_schema.py` and configure `category_cap_percentage = 0.35` under `[scoring]` in `config.toml`.

## Verification

- `make lint` (`black` + `ruff`)
- `.venv/bin/lint-imports`
- `.venv/bin/mypy news_collector/collectors/openalex_collector.py news_collector/collectors/base_collector.py news_collector/collectors/dispatcher.py news_collector/storage/article_repository.py news_collector/reranker/reranker.py news_collector/system/reporting.py`
- `.venv/bin/pytest tests/unit/collectors/test_openalex_collector.py tests/unit/storage/test_article_repository_doi_dedup.py tests/unit/reranker/test_reranker.py tests/unit/system/test_reporting_export_diversity.py tests/test_source_config.py tests/test_config_guardrails.py tests/unit/config/test_sources_catalog_validation.py tests/unit/test_plan_264_wave4_pipeline_leap.py --no-cov -q`
- `make test-contracts` & `make admin-contracts-check` & `make quality-gate`
- Live read-only OpenAlex LATAM query parse check using `work_to_collector_article`
- `.venv/bin/python scripts/validate_plans_ledger.py` & `make inventory-refresh && make inventory-check`

## Checklist

- [x] Author Plan 273 spec and register in `plans/README.md`.
- [x] Implement `OpenAlexCollector` + pure helpers, register in `base_collector.py` and `dispatcher.py`, and add `openalex_latam_oa` to `sources.yaml`.
- [x] Add canonical DOI extraction & pre-scoring deduplication to `ArticleRepository.save_article` and `save_articles_bulk`.
- [x] Add `category_cap_percentage` diversity cap to `rerank_articles`, `reporting.py`, `config_schema.py`, and `config.toml`.
- [x] Write comprehensive unit tests covering OpenAlex collector, DOI deduplication, and category diversity reranking.
- [x] Run live OpenAlex verification, full backend validation gates, refresh inventory, and mark Plan 273 DONE.

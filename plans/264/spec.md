# Plan 264 — Cross-Repo Wave 2 Retirements & Wave 4 Editorial / Pipeline Leap

Status: IN_PROGRESS
Depends on: 263

## Scope

1. **Legacy UI & Desktop Retirements (Wave 2 deletions)**:
   - Retire the legacy Streamlit panel (`apps/refinery/`, `tests_refinery/`, `requirements-refinery.lock`, `news_collector/utils/refinery_helper.py`, `tools/ci/pytest_refinery.toml`, and legacy Streamlit Make/Docker/lock targets) now that `apps/admin/` (Astro) is the sole admin surface.
   - Retire the unused Tkinter desktop config editor (`noticiencias/gui_config.py`, `tools/config_editor.py`, `make config-gui`).
   - Repoint all retained pipeline/published-content/analytics/bulk tests to canonical `news_collector.*` modules so zero production test coverage is lost.

2. **Source Catalog Rebalancing & Bilingual `BasicScorer` (Wave 4.1)**:
   - Rebalance `news_collector/config/sources.yaml` with vetted Spanish, Latin American, Portuguese, climate, ecology, biology, and space institutional/primary sources (`agencia_sinc`, `csic_noticias`, `the_conversation_es`, `nasa_ciencia_es`, `conicet_noticias`, `unam_ciencia`, `eso_noticias_es`, `mongabay_es`, `carbon_brief`, `noaa_climate`, `esa_science`, `plos_biology`, `agencia_fapesp`).
   - Add bilingual Spanish/English indicator lists to `news_collector/scoring/basic_scorer.py` so Spanish-language articles are scored fairly on heuristic fallback without English-only bias.

3. **Unattended Hero Images — Gemini Imagen Adapter & Public-Domain Science Tier (Wave 4.2)**:
   - Add `GeminiImagenTool` satisfying the existing `ImageTool` protocol in `news_collector/logic/workflows/image_autogen.py` (calling Gemini Imagen REST API with `x-goog-api-key` header, bounded timeout, atomic file write).
   - Expose `[image_autogen].backend` (`"codex"` | `"gemini_imagen"`) and `imagen_model` in `noticiencias/config_schema.py` and wire selection in `news_collector/serving/api.py::_start_image_autogen`.
   - Seed `REMOTE_IMAGE_ALLOWLIST` in `news_collector/logic/workflows/image_handler.py` with verified public-domain / CC-BY scientific agency image hosts (`images-assets.nasa.gov`, `www.nasa.gov`, `photojournal.jpl.nasa.gov`, `www.esa.int`, `cdn.eso.org`, `www.noaa.gov`, `upload.wikimedia.org`) while preserving strict fail-closed rejection for all non-allowlisted hosts.

4. **Pipeline Throughput & Retention Hardening (Wave 4.3)**:
   - Drop the top-50 `latest_articles.json` bottleneck in `news_collector/logic/workflows/publication_pipeline.py`: when `process_id` is given and absent from the export (or export is missing), load directly from SQLite `ArticleRepository`, and skip cloning `source_repo_url` in direct `process_id` mode.
   - Batch SQLite cache lookups and writes in `news_collector/scoring/cognitive_scorer.py` (`_get_batch_from_cache` / `_save_batch_to_cache`) and replace the legacy single-limiter circuit-breaker check with provider-chain awareness.
   - Add `prune_processed_before(cutoff)` retention cleanup to `news_collector/storage/webhook_receipt_repository.py`.
   - Pass explicit `purpose="auditor"` in `news_collector/components/editorial/auditor.py` and register `auditor` in `config.toml [llm.purpose_chains]`.

## Acceptance Criteria

- `scripts/check_doc_drift.py`, `make config-docs-check`, `lint-imports`, `ruff`, `black`, `isort`, and targeted + regression `pytest` suites pass.
- All new sources pass `validate_sources()` and `collect_source_strategy_audit()`.
- Bilingual `BasicScorer`, `GeminiImagenTool`, `REMOTE_IMAGE_ALLOWLIST`, DB-direct `process_id` loading, batched `CognitiveScorer` cache, `prune_processed_before`, and `auditor` purpose routing each have deterministic unit tests.

# Plan 264 — Checklist

- [x] Retire legacy Streamlit (`apps/refinery/`, `requirements-refinery.lock`, `refinery_helper.py`) and Tkinter (`gui_config.py`) surfaces; repoint canonical tests and update Makefile/CI/docs
- [x] Rebalance `news_collector/config/sources.yaml` (ES/PT/LatAm + Climate/Ecology/Biology/Space) and add bilingual ES/EN heuristics to `BasicScorer`
- [x] Add `GeminiImagenTool` adapter (`[image_autogen].backend`) and public-domain science `REMOTE_IMAGE_ALLOWLIST` hosts
- [x] Remove pipeline throughput bottlenecks: DB-direct `process_id` loading, batched `CognitiveScorer` cache, `WebhookReceiptRepository.prune_processed_before`, and `auditor` purpose routing
- [x] Add deterministic unit tests and run backend verification gates (`docs-check`, `config-docs-check`, `lint-imports`, `ruff`, `black`, `isort`, `pytest`, `apps/admin`)

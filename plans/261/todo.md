# Plan 261 — Todo

- [x] Create pure policy module `news_collector/editorial/multi_source.py` (`select_corroborating_sources`)
- [x] Upgrade `news_collector/editorial/primary_sources.py` (`with_primary_evidence` kind-aware labels, redundant `source_full_text` dedup, `MAX_EVIDENCE_CHARS_TOTAL = 22000`)
- [x] Upgrade `news_collector/enrichment/primary_source_resolver.py` (hydrate full page text for non-self-primary HTML, arXiv `/html/`, and institutional `self_primary` URLs)
- [x] Add `get_corroborating_candidates` (`window_days=7`, `limit=600`) to `news_collector/storage/article_repository.py` and `news_collector/storage/database.py`
- [x] Wire `_attach_corroborating_sources` into `news_collector/logic/workflows/refinery_engine.py`
- [x] Add multi-source contrast guidance to `config/prompts.yaml` (`editor.system`)
- [x] Add unit & wiring tests (`test_multi_source.py`, `test_primary_sources.py`, `test_substance_gate_wiring.py`)
- [x] Update `docs/PRODUCT_FLOW.md`, `plans/README.md`, and `audit/00_inventory.json`
- [x] Run full test, contract, boundary, lint, import-linter, and live read-only hydration/corroboration verification (`harvard_gazette` 91→4355ch, `uw_news` 340→1287ch, `arxiv_ai` 4807→11844ch; multi-source corroboration 51–73ms with 100% precision on real DB clusters)

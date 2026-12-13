# Plan 260 — Todo

- [x] Create `news_collector/editorial/substance_gate.py` (pure source + article substance gates)
- [x] Update `news_collector/components/editorial/ai_editor.py`:
  - [x] Remove `1.8x` hard-truncation guillotine in `_repair_output`, replace with explicit runaway error
  - [x] Add truncated-section and terminal-punctuation guards in `validate_generated_article_markdown`
  - [x] Block publication on verified Editorial Critic rejection (`E_EDITORIAL_QUALITY`) while preserving Plan 103 fail-open on unverified/infra failures
- [x] Wire `substance_gate` into `news_collector/logic/workflows/refinery_engine.py` (pre-editor source hold + post-editor publication gate)
- [x] Update `news_collector/editorial/audience_fit.py` and `news_collector/enrichment/audience_ranker.py` (remove preprint primary bonus, add preprint & summary-only penalties, tighten rubric)
- [x] Update `news_collector/enrichment/primary_source_resolver.py` to fetch `.full` HTML text for `biorxiv.org`/`medrxiv.org`
- [x] Update `news_collector/scoring/cognitive_scorer.py` (2000-char content + source-depth metadata + niche biomedical preprint penalty)
- [x] Update `config.toml` and `noticiencias/config_schema.py` (`daily_publish.categories`; keep `min_content_length = 500` for RSS admission while `substance_gate.py` enforces `1200`/`1800` before editorial LLM work)
- [x] Upgrade `news_collector/logic/workflows/frontend_publication_validation.py` smoke fixture to match hardened frontend 300-word content-quality gate
- [x] Add/update unit and wiring tests + `tests/conftest.py` seam
- [x] Update active docs (`docs/PRODUCT_FLOW.md`, `docs/config_fields.md`, `plans/README.md`)
- [x] Run lint, config-validate, config-docs-check, plans-ledger, doc-drift, import-linter, contracts, boundaries, and unit suites
- [ ] Run live bounded LLM canary / real dry-run outside sandbox (`make llm-canary`) before marking Plan 260 `DONE` per `docs/AGENTS.md §5.1`

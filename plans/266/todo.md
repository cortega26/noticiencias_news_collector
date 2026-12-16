# Plan 266 — Todo

- [x] Diagnose Ejecución 300 (article `11021`) and Ejecución 296 (article `10767`) from SQLite, Stage 2/4 caches, `publication_attempts/11021.json`, and `collector.log`
- [x] Author `plans/266/spec.md` and `plans/266/todo.md` and register Plan 266 in `plans/README.md`
- [x] Harden `enrichment` prompt and add `fact_check_draft_grounding` prompt in `config/prompts.yaml`
- [x] Update `news_collector/components/editorial/fact_check_correction.py` with fail-closed `draft_grounding_check` and bounded `regenerate_enrichment`
- [x] Wire `draft_grounding_check`, `regenerate_enrichment`, cache bypass, and `avoid_claims` feedback in `news_collector/components/editorial/ai_editor.py`
- [x] Raise `fact_check` / `audience` Gemini `max_tokens` in `config.toml` and add `MAX_TOKENS` diagnostic logging in `news_collector/infrastructure/llm/gemini_provider.py`
- [x] Fix live-discovered source-footer divider truncation false positives (`markdown_validation.py`, `substance_gate.py`, `ai_editor._repair_output`) and URL numeric-ID grounding false positives (`grounding.py`)
- [x] Add regression tests in `test_fact_check_correction.py`, `test_fact_check_verification.py`, `test_gemini_provider_coverage.py`, `test_generated_article_guardrails.py`, and `test_evidence_gate.py`
- [x] Run backend & frontend validation gates (`black`, `isort`, `ruff`, `mypy`, `lint-imports`, `test-contracts`, `test-boundaries`, `quality-gate`, `config-docs-check`, `docs-check`, `plans-ledger-check`, `weak-tests`, `check:contract-sync`)
- [x] Run live canaries (`llm-canary`, `fact_check_canary`, live draft-grounding check on Run 300/296 artifacts) and record evidence in `plans/266/tests/results.md`
- [x] Select 3 random highly-rated articles (`8636`, `10127`, `7983`), publish all 3 through the real publication workflow, and audit logs for errors or unexpected behaviors

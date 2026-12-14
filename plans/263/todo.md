# Plan 263 — Wave 0 Todo

- [x] Create `apps/admin/src/lib/sanitize.ts` (`escapeHtml`, `safeHttpUrl`) + unit tests; replace 8 duplicate `esc()` helpers & harden URLs + headers.
- [x] Harden `gemini_provider.py` (`x-goog-api-key` header, native `systemInstruction` for `gemini-*`, `?alt=sse`, fail-fast non-retryable 4xx) + update tests.
- [x] Fix `health.py` (chain-aware `CompositeHealthChecker`), `factory.py` (multi-provider `check_health`, remove in-place `provider.timeout` mutation), `rate_limiter.py` (enforce `retry_after` cooldown), `nvidia_provider.py` (lazy reusable `self.async_client`) + tests.
- [x] Fix `serving/api.py` (`_STATIC_FILE_CACHE` bounded by path, project-root path anchoring for `prompts.yaml`, security response headers) + tests.
- [x] Fix `publication_pipeline.py` (3-way source collision check, close locally-created `DatabaseManager`) + tests.
- [x] Fix `refinery_engine.py` (fail-open `try/except` in readability/prose hygiene, replace bare `assert` with `RuntimeError`) + tests.
- [x] Fix `storage/database.py` (thread-safe `get_database_manager`, record `editorial_decisions` in `reject_article_editorially`) + tests.
- [x] Fix `scoring/basic_scorer.py` (`engagement_potential` fallback key, non-mutating `score_article_async`, structured logging) + `ai_editor.py` (atomic stage cache writes) + tests.
- [x] Run targeted backend & admin verification suites (`ruff`, `black --check`, `isort --check-only`, 307 LLM unit tests, 11 Wave 0 regression tests, 124 admin tests + admin lint).

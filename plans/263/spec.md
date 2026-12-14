# Plan 263 — Wave 0 Security, Correctness & Reliability Hardening

## Goals

Eliminate verified security vulnerabilities, memory/connection leaks, silent fail-open violations, and single-provider LLM kill-switch failures across `noticiencias_news_collector` and `apps/admin/`.

### Acceptance Criteria

1. **Admin UI XSS & URL safety (`apps/admin/`)**:
   - Single shared `escapeHtml()` (escaping `&`, `<`, `>`, `"`, `'`) and `safeHttpUrl()` (allowing only `http:` / `https:` URLs) in `apps/admin/src/lib/sanitize.ts`, re-exported by `imageDesk.ts`.
   - All 8 duplicate vulnerable `esc()` helpers across `apps/admin/src/pages/*.astro` removed and replaced with `escapeHtml()`.
   - External URL `href` interpolations (`article.astro`, `triage.astro`, `quality.astro`, `publishWaiting.ts`) validated via `safeHttpUrl()`.
   - `AdminLayout.astro` emits baseline security meta/headers and FastAPI `create_app()` emits `X-Content-Type-Options: nosniff` and `X-Frame-Options: DENY` headers.
2. **Gemini API security, native `systemInstruction`, and retry hygiene (`gemini_provider.py`)**:
   - API key moved from `?key=` query string to `x-goog-api-key` HTTP header across `_endpoint_url`, `generate_async`, `generate_sync`, and `check_health`. Streaming uses `?alt=sse` cleanly.
   - `gemini-*` models send `system` via native `systemInstruction: {"parts": [{"text": system}]}` (preserving inline fallback for `gemma-*` models which reject `systemInstruction`).
   - Non-retryable 4xx responses (`400`, `401`, `403`, `404`, `422`) fail fast without exponential backoff retry loops; 429s in `generate_sync` raise `RateLimitError` cleanly when exhausted or breaker opens.
3. **LLM health-check resilience & rate-limiter correctness (`health.py`, `factory.py`, `rate_limiter.py`, `cognitive_scorer.py`, `nvidia_provider.py`)**:
   - `resolve_health_checker()` probes configured providers in active chain priority order (succeeding if any configured provider is healthy) instead of unconditionally letting NVIDIA NIM disable the entire LLM system when Gemini / OpenAI-compatible / Ollama providers are healthy.
   - `FallbackProvider.check_health()` checks all providers in `self.providers` (returning `(True, ...)` if any is healthy) instead of checking only `self.providers[0]`.
   - `FallbackProvider.generate_sync` / `generate_async` stop mutating `provider.timeout` in place across threads; timeout is passed cleanly via `kwargs`.
   - `CircuitBreaker.record_rate_limit(retry_after)` honors `retry_after` by persisting the active cooldown duration until the breaker closes/resets.
   - `NvidiaProvider.generate_async` reuses `self.async_client` instead of constructing/tearing down a new `httpx.AsyncClient` on every request.
4. **Serving, Pipeline, Refinery, Storage & Scorer Correctness (`api.py`, `publication_pipeline.py`, `refinery_engine.py`, `database.py`, `basic_scorer.py`, `ai_editor.py`)**:
   - `_STATIC_FILE_CACHE` in `serving/api.py` keys by `str(path) -> (signature, value)` (bounded to 1 entry per path, no unbounded memory leak).
   - Admin `/v1/admin/prompts` and `/v1/admin/content*` anchor default paths to project root (`_project_root()`) instead of process CWD.
   - `publication_pipeline.py` skips `key in ambiguous_names` so 3rd+ colliding source display names cannot silently win fallback resolution; closes locally created `DatabaseManager` instances cleanly on teardown (accepting optional injected `db_manager`).
   - `refinery_engine.py` wraps `_record_advisory_stages` readability and `_record_prose_hygiene_stages` (`check_voice_tics`, `find_guarantee_language`) in fail-open `try/except`, and replaces bare production `assert` statements (`lines 832, 881, 914`) with explicit `RuntimeError`.
   - `storage/database.py` guards `get_database_manager()` with a `threading.Lock`, and `reject_article_editorially` dual-writes an `editorial_decisions` row (`decision="rejected"`) alongside the legacy metadata write.
   - `scoring/basic_scorer.py` fixes exception fallback key `"engagement_potential"`, copies caller `article_dict` before mutating date fields, and replaces `print`/`traceback.print_exc` with structured `logger.exception`.
   - `components/editorial/ai_editor.py` writes stage cache files atomically via temp file + `os.replace`.

## Verification

- `make lint`
- `make test` (targeted unit suites + full unit suite)
- `make test-contracts`
- `make test-boundaries`
- `make admin-lint && make admin-test && make admin-build`
- Targeted regression tests for every bug/security fix above.

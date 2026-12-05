# Plan 232 regression coverage

Tests live in `tests/unit/editorial/test_primary_sources.py` and exercise the production resolver with fake HTTP sessions. Required behaviors: block an unsafe redirect before requesting it; stop a redirect loop after the configured maximum; read no more than `MAX_PAGE_BYTES`; skip PDF content before HTML parsing; and percent-encode reserved DOI characters in the Crossref URL.

## Execution evidence

- Focused resolver and source-gate tests: 47 passed.
- Focused `primary_source_resolver.py` coverage: 94% lines and branches combined by the repository ratchet's per-file accounting (140 statements, 6 missed; 50 branches, 6 partial).
- `make lint`, `make lint-imports` (1 kept, 0 broken), `make test-boundaries` (3 passed), direct resolver mypy, and commit whitespace checks passed.
- Independent review found no concrete issues.
- `make type` remains incomplete because `tests/unit/test_headless_enricher_simple.py::TestHeadlessEnricherLogic::test_enrich_flow` fails both on this branch and clean base `6cb1462c`.

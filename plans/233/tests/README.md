# Plan 233 regression coverage

Tests live in `tests/unit/editorial/test_source_integrity.py`. They verify exact normalized URL matching and complete DOI matching, including rejection of prefix collisions and acceptance of DOI values delimited by prose punctuation or embedded in an evidence URL.

## Execution evidence

- Baseline focused suite: 16 passed; no in-scope drift from `6cb1462c`.
- Updated focused suite: 19 passed.
- `make lint`, `make lint-imports` (1 kept, 0 broken), and direct mypy for `source_integrity.py` passed.
- Focused module coverage: 95% (143 statements, 4 missed; 56 branches, 5 partial). The full `make type` gate remains incomplete because the same unrelated test fails on clean base, as recorded under Plan 232.
- Independent review caught case-sensitive extraction of evidence URLs; the extractor now accepts uppercase schemes, covered by the normalized exact-match test.
- Follow-up review of the corrected commit found no remaining issues.

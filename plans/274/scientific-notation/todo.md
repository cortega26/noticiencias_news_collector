# Plan 274 — Todo

- [x] Create `news_collector/editorial/scientific_notation.py` with pure formatter, Unicode script maps, protected-span handling and curated formula/ion/unit rules
- [x] Upgrade `source_integrity.strip_inline_latex` to convert `_`/`^` scripts to Unicode and sanitize source titles with the formatter
- [x] Wire normalization into `editorial_publication_artifact.py` (frontmatter display fields, body, image alt) preserving fact-check attestation sealing
- [x] Add `tests/unit/editorial/test_scientific_notation.py` and update/extend source-integrity and artifact tests
- [x] Run targeted pytest suites and backend gates (`lint`, `type`, `test-contracts`, `test-boundaries`, `docs-check`, `plans-ledger-check`, `inventory-check`)
- [x] Record verification evidence in `plans/274/scientific-notation/tests/results.md`
- [ ] Open/merge backend PR; deploy runtime according to repository process

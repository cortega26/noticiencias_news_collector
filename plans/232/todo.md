# Plan 232 TODO

- [x] Confirm plan drift and run the clean-base lint and focused-test baseline (lint passed; 42 focused tests passed).
- [x] Implement bounded redirect-safe HTML fetching and encode Crossref DOI paths.
- [x] Add the five regression cases from the audit plan and pass the focused suite.
- [x] Commit the isolated plan change and run `make lint`, `make lint-imports`, `make test-boundaries`, focused resolver tests, and a direct mypy check for the changed resolver.
- [x] Measure focused resolver coverage at 94% (target: at least 90%); independent review found no concrete issues.
- [ ] Get `make type` and the full unit coverage ratchet to exit 0. Current blocker: `tests/unit/test_headless_enricher_simple.py::TestHeadlessEnricherLogic::test_enrich_flow` also fails on clean base `6cb1462c`.
- [ ] Update the root plan receipt/index in the canonical WIP without replacing unrelated edits, and apply the validated code patch.

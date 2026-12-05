# Plan 233 TODO

- [x] Confirm no plan drift, run baseline lint, and pass the focused source-integrity suite (16 tests).
- [x] Replace substring grounding with exact normalized URL and complete DOI sets, including identifiers embedded in `doi.org` evidence URLs.
- [x] Add prefix-URL, truncated-DOI, and exact-match regression cases; focused suite passes (19 tests).
- [x] Run `make lint`, `make lint-imports`, direct mypy for the changed module, and measure changed-module coverage at 95%.
- [x] Complete independent review. Fixed the uppercase evidence-scheme finding with a case-insensitive URL extractor and regression coverage.
- [ ] Get `make type` and the full unit coverage ratchet to exit 0. The repository-wide gate remains affected by the pre-existing plan 232 baseline test failure; the focused changed-module coverage passes.
- [ ] Update the canonical plan receipt/index without replacing WIP, and apply the validated patch.

# Plan 241 implementation

- [x] Measure the resolver on 60 real candidates (18 s, 38 % `none_found`).
- [x] `editorial.primary_sources`: `screen_blocks` and `is_first_party_source`
      (one predicate for the screen, the API and the early hold).
- [x] `enrichment/primary_source_screen.py`: screen, store, reuse, retry
      `fetch_failed`, isolate crashes.
- [x] `CollectionRunWorkflow`: screen after the export; advisory, loud, in the
      run summary; export path and resolver injectable for tests.
- [x] API: `publishable` view hides blocked items, `include_unsourced`,
      `meta.hidden_without_primary_source`, `primary_source_status`; blocked
      items are never `publishable`.
- [x] Engine: early `missing_primary_source` hold before any LLM call; never on
      a resumed snapshot; hold shared with the final gate.
- [x] Triage: counter, toggle and badges; admin test for the toggle.
- [x] Tests: screen (5), early hold (4), API (1), GUI (1); suite 4794 passed.
- [x] Live screen on a DB copy: 14 of 50 hidden.
- [x] PR #467 merged (`b56db73f`), deployed to `_deploy` 2026-12-06.
- [x] Production backfill: 50 screened, 14 blocked (`none_found` 14,
      `resolved` 19, `self_primary` 16, `first_party` 1). The API lists 29
      publishable and reports `hidden_without_primary_source=13`; `/triage`
      serves the counter and the toggle.

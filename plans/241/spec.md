# Plan 241: Only articles with a primary source reach triage

## Goal

An article whose source page links no primary source (study, DOI, journal,
preprint or institution) cannot be published (`missing_primary_source`, plan
228). Today it still appears in triage and in the daily job's candidate list,
and the pipeline discovers the hold after the editor, the critic and the
headlines have run (run 239: about 7 minutes of LLM calls). Screen the
shortlist once, at export time, and keep held articles out of triage by
default.

## Evidence (2026-12-06)

- Live sample, 60 top `completed` candidates of the last 3 days, real
  resolver, 8 threads: 18 s wall time. 38 % `resolved`, 23 % `self_primary`,
  38 % `none_found`, 0 % `fetch_failed`; no `none_found` was first-party.
- Triage "publishable" is the export shortlist (top 50 per collection) minus
  in-flight items; `scripts/ops/daily_publish.py` picks from the same API
  listing (`status=publishable`, `page_size=50`).
- The final gate (`primary_source_verdict`) passes a post when a source is
  first-party, when the resolver appended primary links, or when the editor
  cited a DOI/journal URL itself. With `none_found` and a non-first-party
  source only the last path remains, and the resolver already scanned that
  page's links and DOIs.

## Decisions

1. `news_collector/enrichment/primary_source_screen.py`:
   `screen_shortlist(manager, article_ids, *, resolver, is_first_party, max_workers=8)` resolves
   articles without a stored screen (or with `fetch_failed`), stores
   `article_metadata["primary_source_screen"] = {status, first_party,
   link_count, checked_at, blocks}` and returns counts. Pure classification
   `screen_blocks(screen)`: `status == "none_found"` and not `first_party`.
   The stored key is not `primary_resolution`: publication still resolves on
   its own (evidence text, fingerprint) and the export payload is unchanged.
2. `CollectionRunWorkflow` runs the screen after the export, as an advisory
   step with its own progress step and summary counts. A crash is logged as an
   error and reported in the summary; it never fails the collection, and
   unscreened items stay visible (unknown is not "no").
3. `GET /v1/admin/articles?status=publishable` hides items whose screen blocks
   publication unless `include_unsourced=true`; the envelope reports
   `meta.hidden_without_primary_source`. Each item carries
   `primary_source_status` (`resolved | self_primary | first_party |
   none_found | fetch_failed | unchecked`).
4. Triage shows "N ocultos sin fuente primaria" with a toggle to list them, and
   a badge for `fetch_failed`/`unchecked`.
5. Publication backstop: when `_attach_primary_sources` resolves now (not on a
   resumed snapshot) and gets `none_found` for a non-first-party source, the
   article is held with `missing_primary_source` before any LLM call (manual
   URL ingest, old shortlists, toggled items). Sealed drafts are never
   re-judged.

## Out of scope

- Re-ranking the export so the shortlist refills to 50 visible items.
- Retrying `fetch_failed` on a schedule (they are retried on the next export).

## Verification

- Unit tests: screen classification, idempotent storage, crash isolation,
  API hiding/count/toggle, early hold before the editor, no early hold on a
  resumed snapshot.
- Contracts regenerated; admin tests; full unit suite.
- Live: run the screen on the current shortlist; compare the hidden count with
  the 38 % sample; confirm triage shows the counter.
- Result on a copy of the production DB (2026-12-06): 50 shortlisted articles
  screened in 10 s; 14 hidden (28 %), 1 kept as first-party, 19 resolved, 16
  self-primary. A second pass reused all 50 with no network call.

# Plan 235: Admin triage, content reset, and image upload accessibility

## Goal

Prevent stale collection-poll responses from changing the triage UI, make the
published-content bulk reset match its serving API contract, and keep the
Images desk file picker keyboard reachable.

## Decisions and contracts

- Collection polling stays owned by the triage page. One request may be in
  flight per poll run. A monotonically increasing run token makes responses and
  errors from replaced or terminal runs inert. Terminal statuses and
  authentication failures invalidate the active token.
- A successful run always refreshes the queue after its completion delay, even
  if another start attempt changes the status in the meantime; only hiding the
  old status is generation-guarded.
- Bulk reset accepts only non-empty refinery IDs. The client limit is five,
  matching the backend route batch_cap=5. The generated wire type exposes
  succeeded, failed (with refinery ID and error), not_processed, and cap_note;
  the handwritten admin type includes these optional response fields.
- Successful IDs leave the selected set. Failed and not-processed IDs remain
  selected and appear in a persistent accessible result summary.
- Rows without a refinery ID have disabled checkbox and unpublish controls,
  with an explanatory title and visible row hint.
- The image file input remains native and focusable via sr-only; its label
  shows a focus ring with focus-within utilities.
- No backend route, OpenAPI document, or Refinery application changes.

## Acceptance criteria

1. A delayed response from a previous collect run cannot overwrite a newer
   terminal status or trigger stale error handling.
2. Poll ticks do not issue overlapping status requests; an old tick cannot
   release the in-flight guard for the current run.
3. Bulk selection contains at most five unique refinery IDs. Select-all
   includes only eligible rows, and any cap is explained.
4. Bulk results retain failed and deferred IDs and display their per-item
   reasons; only successful IDs are removed from selection.
5. Image upload can be reached by keyboard and its wrapper exposes visible
   focus styling.
6. Admin tests, lint, Astro check, and build pass.

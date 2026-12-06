# Plan 239: Recover stranded publication drafts and name every publication failure

## Goal

Recover the seven sealed drafts left behind by the plan 238 regression, and make
sure a publication failure always states its cause, so the next silent
regression is visible on its first occurrence instead of after three days.

## Evidence (2026-12-06)

- Runs 222, 231, 232, 236, 238, 240 and 241 failed while resuming a draft that
  had passed every editorial gate and was only waiting for an image. Each run is
  `failed`, but its checkpoint is still `waiting_for_image` with a sealed draft,
  and every image is ready. `PublicationRunWorkflow.reconcile_waiting` only
  reads `waiting_for_image` runs, so nothing retries them.
- Those runs reported `error_code=null` and the message "validación de frontend
  u otra etapa". The contract guard returned `False` without
  `_last_blocked_error`, so `process_articles` fell back to a generic message.
  The real cause (four `extra_forbidden` fields) appeared only in the attempt
  JSON.
- Replaying the seven real checkpoints through the plan 238 validator: all
  validate, the editorial fingerprint is unchanged, and primary sources are not
  re-resolved.

## Decisions

- `PublicationCheckpointRepository.stranded_waits()` lists failed publication
  runs that still hold a `waiting_for_image` checkpoint and gives an
  eligibility decision for each (read-only).
- `requeue_stranded_wait(run_id, reason)` moves an eligible run back to
  `waiting_for_image` with a compare-and-swap on status and metadata. It records
  the previous error under `run_metadata.requeues` (explicit evidence, LAW-B6).
  It never dispatches work: the running reconciler resumes the sealed draft.
- Eligibility requires all of: every checkpoint is `waiting_for_image` or
  `succeeded`; the source revision is unchanged; the article has no
  `published_url`; no newer publication run for the same article is
  queued/running/waiting/succeeded.
- `scripts/ops/requeue_stranded_publications.py` is read-only by default and
  needs `--apply` to write. A requested `--run-id` that is ineligible exits 1.
- `_apply_contract_guard` sets `error_code=contract_validation_failed` with the
  rejected field names.
- A `False` return with no blocked error names its last failed stage
  (`publication_stage_failed` plus `failed_stage`), or reports
  `publication_stage_unknown` when no stage was recorded.

## Acceptance

- `tests/unit/storage/test_stranded_publication_requeue.py`: requeue plus audit
  record, idempotency, newer-run, published-article and changed-source guards,
  and script dry-run versus `--apply`.
- `tests/unit/logic/workflows/test_publication_failure_attribution.py`:
  contract code with field names, and named-stage and unknown-stage fallbacks.
- Dry run against the production DB lists exactly runs 222-241 as eligible and
  skips run 86 (superseded by succeeded run 90).
- After deploy, requeue run 241 first as a canary: it must resume with
  `reused_checkpoint=True` and open a frontend PR before the other six are
  requeued.

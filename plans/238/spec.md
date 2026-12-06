# Plan 238: Publication enrichment survives the contract guard on resume

## Goal

Stop publication requests from failing at `contract_validation` when a draft
parked for an image is resumed. Make the enrichment contract explicit so the
next enrichment field cannot reintroduce the same failure silently.

## Evidence

Six of the ten most recent publication requests (runs 231, 232, 236, 238, 240,
241; plus 222 earlier) ended `failed` at `contract_validation` with
`4 validation errors for CollectorArticleModel: primary_sources, primary_evidence,
primary_resolution, source_first_party: Extra inputs are not permitted`.

Mechanism: `_attach_primary_sources` (plans 228/230) adds four keys after the S1
guard. A draft that needs an image is checkpointed with those keys. On resume,
`replay.article` goes through the guard again, and `CollectorArticleModel`
(`extra="forbid"`, sealed contract) rejects them. The draft was already sealed
and gated; it is stranded in `waiting_for_image`.

The existing resume test used a local validator that did not match production
and never enabled `primary_source_resolver`, so it could not catch this.

## Decisions and contracts

- `CollectorArticleModel` and its contract stay unchanged (LAW-F1).
- `PIPELINE_ENRICHMENT_KEYS` (in `news_collector/contracts/adapters.py`) is the
  single list of pipeline enrichment keys. `split_pipeline_enrichment` separates
  them from collector content.
- `validate_collector_payload` is module-level in
  `news_collector/logic/workflows/publication_pipeline.py`. It validates only
  collector content, then returns the enrichment verbatim. It is not skipped on
  replay, and enrichment is not re-resolved (resolution stays once per article).
- Enrichment is passed through unchanged because `editorial_fingerprint` hashes
  it. Dropping or re-resolving it would discard the sealed draft.
- The drift guard is a parity test, not a runtime assertion: the keys written by
  `_attach_primary_sources` must equal `PIPELINE_ENRICHMENT_KEYS`. A runtime
  check on a literal dict would be tautological.
- Test stubs that duplicated the validator now import the production function,
  so they cannot drift from it again.

## Out of scope (follow-up plans)

- Fail-fast/classified publication failures and the requeue script for stranded
  checkpoints (Phase 2; touches files with uncommitted WIP).
- Headline generation for preprints (`E_HEADLINE_EVIDENCE`).
- Early evaluation of the `missing_primary_source` gate.

## Acceptance

- `tests/unit/logic/workflows/test_editorial_image_wait_resume.py` passes with
  and without a primary-source resolver. With one, the resumed run reuses the
  checkpoint (no editor calls), the resolver runs exactly once, and no
  `contract_validation` failure occurs.
- `tests/unit/contracts/test_pipeline_enrichment_contract.py` passes: split
  purity, verbatim enrichment, unknown keys still rejected, validator output is
  a fingerprint fixed point, and `_attach_primary_sources` writes exactly
  `PIPELINE_ENRICHMENT_KEYS`.
- The resume test failed before the fix with the four `extra_forbidden` errors
  from run 241 (red observed).
- Ruff lint and format pass on touched files. Pre-existing format drift in
  `refinery_engine.py` and `tests/test_refinery_contract_enforcement.py` is not
  part of this change.

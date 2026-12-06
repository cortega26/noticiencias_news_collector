# Plan 240 implementation

## Status

- [x] Read the run 237 journal: each regeneration rewrote every field.
- [x] Confirm the four cached stage-2 bodies match what the critic judged (sha256).
- [x] `_publication_status_note` from collector `is_preprint` metadata into `_evidence_context`.
- [x] `rejected_headlines` passed to every regeneration as an untrusted block.
- [x] `tests/unit/editorial/test_headline_regeneration_edits.py` (5 tests); editorial suite 724 passed.
- [x] Live A/B replay on 6173, 5991, 7558, 9503 (old vs new code, same models, one run each):
  new code approved 4/4 on the first attempt (4 critic calls); old code also
  ended 4/4 but 5991 and 7558 needed a regeneration (6 critic calls). The
  original holds were stochastic and did not reproduce, so this is directional
  evidence (fewer attempts), not proof. No cache or DB writes.
- [ ] PR, CI, merge, deploy to `_deploy`.

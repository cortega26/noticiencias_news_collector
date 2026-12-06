# Plan 243: A deploy completes the attempt a failed check rejected

## Goal

When an article PR fails a Content Guard check, is fixed and is merged, the
backend must record the article as published. Before this plan it stayed
`rejected` forever, and the site served it.

## Evidence (2026-12-06)

- Every attempt rejected by a failed `validation_result` was merged
  afterwards, 6 of 6. Each has a stored `publish_complete` receipt:

  | Attempt | Article | PR | Deployed |
  |---|---|---|---|
  | 28 | 4021 | #357 | 2026-10-27 |
  | 29 | 3941 | #358 | 2026-10-27 |
  | 37 | 5357 | #391 | 2026-11-09 |
  | 42 | 6157 | #406 | 2026-11-09 |
  | 46 | 6736 | #414 | 2026-11-24 |
  | 58 | 8533 | #483 | 2026-12-06 |

- Two independent causes. Each one alone kept the article `rejected`:
  1. `REJECTED` was terminal, so a later deploy got `terminal_state_conflict`.
     This was the only cause for 28, 29 and 46: the same bytes passed on a
     re-run.
  2. Deploy correlation required the bytes recorded at `pr_created`. A PR
     edited before its merge (a dead link fixed in #483) is
     `attempt_not_found`. This hit 37, 42 and 58.
- On #483 the unmatched receipt is retryable, so
  `noticiencias-webhooks-pull.service` failed every 15 minutes until the
  receipt ran out of retries.
- `test_unmatched_deploy_cannot_override_an_authentic_failure` encoded
  cause 2 as intended behavior. Its fixture is the same PR with different
  bytes, which in production is exactly the fixed PR.

## Decisions

1. Deploy correlation. The exact bytes are tried first. Otherwise the only
   attempt behind the same article and PR number completes, and the
   `deployed` event records `content_drift`
   (`pr_created_sha256`, `deployed_sha256`). Two attempts behind one PR stay
   ambiguous, and nothing is guessed.
2. A deploy supersedes only a check-failure rejection: one whose `rejected`
   events all come from `validation_result`.
   - That `REJECTED → COMPLETED` happens in one audited transaction, with
     `supersedes_check_failure` in the event, and moves the article from
     `rejected` to `completed`.
   - Rejections for a PR closed unmerged, a superseded attempt or a legacy
     projection stay terminal.
   - The generic legal map is unchanged.
3. The check-pass and check-fail callbacks keep exact-bytes correlation, so
   a pass never certifies other bytes.
4. `apply_publish_complete(..., occurred_at=)` keeps the real deploy time
   for replays.
5. `scripts/ops/replay_deploy_evidence.py` (dry-run by default, `--apply`)
   replays the stored receipts for the attempts rejected before this rule.
   It is idempotent and backs up nothing itself; take a DB backup first.

## Out of scope

- A failed check still rejects the attempt (and the article) right away.
  Keeping it in flight until the PR closes would need a new event type,
  which means a CHECK-constraint migration. The deploy now repairs the state
  either way.

## Verification

- `tests/unit/logic/workflows/test_deploy_supersedes_check_failure.py`
  (7 tests). They cover:
  - drift with and without a failed check;
  - the real deploy time;
  - idempotence;
  - closed unmerged stays terminal;
  - two attempts behind one PR;
  - a check pass still exact.
- The old test is rewritten as "a deploy for another PR cannot override".
- `tests/unit/ops/test_replay_deploy_evidence.py` (3 tests).
- DB copy: the dry-run lists the 6. `--apply` completes the 6 with their
  real deploy times; a second run finds 0.

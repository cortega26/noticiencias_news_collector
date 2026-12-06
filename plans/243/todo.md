# Plan 243 implementation

## Status

- [x] Evidence: 6/6 check-rejected attempts merged; stored deploy receipts for all.
- [x] Deploy correlation with recorded drift; ambiguity refused.
- [x] Deploy supersedes only check-failure rejections; projection from `rejected`.
- [x] `occurred_at` for replays; `scripts/ops/replay_deploy_evidence.py`.
- [x] Tests: 7 lifecycle + 3 script; old test rewritten; unit suite 4804 passed.
- [x] DB copy: `--apply` completed the 6; second run found 0.
- [ ] Merge, deploy.
- [ ] Back up the production DB, run `replay_deploy_evidence.py`, then run it
      again with `--apply`; check the 6 articles are `completed`.
- [ ] Check `noticiencias-webhooks-pull` no longer fails on #483.

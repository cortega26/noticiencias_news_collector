# Plan 239 implementation

- [x] Verify the plan 238 diagnosis against `workflow_runs` and replay the 7 real checkpoints through the new validator.
- [x] Confirm the deploy checkout (`_deploy/noticiencias_news_collector`, systemd) already runs 98b0d76f.
- [x] Stranded-wait detection and audited requeue in `PublicationCheckpointRepository`.
- [x] `scripts/ops/requeue_stranded_publications.py` (dry run by default).
- [x] Explicit `contract_validation_failed` code and named-stage fallback in `RefineryEngine`.
- [x] Tests: 14 new, plus the existing repository and engine suites.
- [x] Dry run on the production DB: runs 222, 231, 232, 236, 238, 240, 241 eligible; run 86 skipped.
- [x] Full unit suite (4774 passed, 41 skipped), ruff, mypy, import-linter.
- [x] PR #464, CI (Codacy CCN fixed), merge `90d4040d`, deploy to `_deploy`.
- [x] Deploy finding: `_deploy/data/image-briefs` held per-file symlinks that failed the
  brief path-containment check (no brief ever looked ready), and `data/exports` was the
  stale tracked copy. Both now symlink the canonical directories (skip-worktree).
- [ ] Canary requeue of run 241, then the other six.
- [x] Follow-up: a requeued run kept the failed attempt's `summary`, so the admin
      GUI showed the old error while the draft waited. The requeue now moves it
      to `requeues[].previous_summary` and sets `{"waiting_for_image_count": n}`.

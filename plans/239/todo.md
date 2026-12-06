# Plan 239 implementation

- [x] Verify the plan 238 diagnosis against `workflow_runs` and replay the 7 real checkpoints through the new validator.
- [x] Confirm the deploy checkout (`_deploy/noticiencias_news_collector`, systemd) already runs 98b0d76f.
- [x] Stranded-wait detection and audited requeue in `PublicationCheckpointRepository`.
- [x] `scripts/ops/requeue_stranded_publications.py` (dry run by default).
- [x] Explicit `contract_validation_failed` code and named-stage fallback in `RefineryEngine`.
- [x] Tests: 14 new, plus the existing repository and engine suites.
- [x] Dry run on the production DB: runs 222, 231, 232, 236, 238, 240, 241 eligible; run 86 skipped.
- [x] Full unit suite (4774 passed, 41 skipped), ruff, mypy, import-linter.
- [ ] PR, CI, merge, deploy.
- [ ] Canary requeue of run 241, then the other six.

# Plan 242 implementation

## Status

- [x] Inventory of the four units and the code each one really imports.
- [x] `config/systemd/`: seven units on `_deploy`, `PYTHONPATH`, `SERVING_RELOAD=0`.
- [x] `scripts/ops/deploy_runtime.py` (dry-run by default, `--apply`).
- [x] `tests/unit/ops/test_deploy_runtime.py` (28 tests).
- [x] Live dry-run against `_deploy`: blocked by
      `noticiencias-webhooks-pull.service.d/90-noticiencias-runtime.conf` (exit 3).
- [x] Reconcile without `GITHUB_TOKEN` exits 2 (`--allow-anonymous` opts out);
      the unit requires `reconcile.env`. 2 tests.
- [ ] Merge.
- [ ] Create `~/.config/noticiencias-reconciler/reconcile.env` (mode 600) with
      only `GITHUB_TOKEN`.
- [ ] Migration: move the drop-in aside as `*.disabled-plan242`, then run
      `deploy_runtime.py --apply`.
- [ ] Run `noticiencias-webhooks-pull.service` by hand and check its journal
      shows the `_deploy` paths.
- [ ] Run `reconcile_publication_attempts.py --github --dry-run` from `_deploy`.
- [ ] Run an import smoke of `daily_publish.py`, then check the next 07:30 run
      in the journal.
- [ ] After a week without incidents, remove
      `~/.local/share/noticiencias-serving-*`.

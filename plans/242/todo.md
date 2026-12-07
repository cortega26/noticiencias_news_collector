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
- [x] Merged as PR #469 (`3569bb4c`).
- [x] `reconcile.env` created (mode 600, only `GITHUB_TOKEN`; GitHub API 200).
- [x] Migration: drop-in renamed `*.disabled-plan242`; units backed up in
      `backups/systemd-units-pre-plan242-*`; `--apply` installed 4 units,
      restarted the admin (`SERVING_RELOAD=0`, healthz 200).
- [x] `noticiencias-webhooks-pull` started by hand: `_deploy` python, exit 0.
- [x] Reconcile `--github --dry-run` in the unit environment (systemd-run):
      reads `still open` instead of `unknown`.
- [x] `daily_publish.py --help` in the unit environment: exit 0.
- [x] 2026-12-07 runs from `_deploy`: reconcile 06:15 exit 0 (1 attempt `stale_pr_open`, #463 open draft); daily-publish 07:30 exit 0 (run 244, article 7297 → PR #484); webhooks-pull 09:00 exit 0.
- [ ] After a week without incidents, remove
      `~/.local/share/noticiencias-serving-*`.

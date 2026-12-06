# Plan 242: Every runtime unit runs from the deploy checkout

## Goal

All Noticiencias systemd units run the same code: the detached `origin/main`
checkout at `~/VS_Code_Projects/_deploy/noticiencias_news_collector`. That
checkout moves only through `scripts/ops/deploy_runtime.py`, which refuses to
move it while the pipeline is busy.

## Evidence (2026-12-06)

| Unit | Code it actually ran |
|---|---|
| `noticiencias-admin.service` | `_deploy` (moved by hand on 2026-12-06) |
| `noticiencias-daily-publish.service` | canonical checkout, **with uncommitted WIP**: the canonical venv has an editable install, so `WorkingDirectory` does not decide the code |
| `noticiencias-reconcile-publications.service` | `~/.local/share/noticiencias-serving-5d55a662`, a copy made on 2026-10-26 |
| `noticiencias-webhooks-pull.service` | `~/.local/share/noticiencias-serving-2b32e458` through a drop-in, also a copy from October |

- The copies were the right idea (run `main`, not the WIP), but every change
  needed a manual re-copy (`todo-webhook-inbox-deploy.md`). They are six weeks
  stale.
- The tracked units in `config/systemd/` still point at the canonical checkout,
  and the reconcile and webhook units are not tracked at all.
- `scripts/dev/admin_stack.sh` runs uvicorn with `--reload` by default. A
  `git checkout` in the deploy checkout restarts the API under a running
  publication (runs 58/60). `SERVING_RELOAD=0` already exists for this.
- `_deploy/.venv` has no editable install. The scripts add the repo to
  `sys.path` themselves (`daily_publish` prepends it; the other two append
  it), so `PYTHONPATH` is set explicitly.
- The GitHub reconciler (`--github`) read PRs **anonymously** in every
  version: no unit loads `GITHUB_TOKEN`. Anonymous reads share 60
  requests/hour per IP with every other tool on the machine. On 2026-12-06
  at 19:45 the budget was spent (HTTP 403), every PR read as `state unknown`,
  and nothing would have been reconciled, with exit 0.
- `config.toml` is identical in both checkouts. `_deploy/data/*`, `.env` and
  `cloudflare.env` are symlinks to the canonical ones, so state is shared.

## Decisions

1. `config/systemd/` tracks all seven units (admin, plus three services and
   their timers). Each service runs from `%h/VS_Code_Projects/_deploy/...`.
   The Python services set `PYTHONPATH` to that root and use its venv.
2. The admin unit sets `SERVING_RELOAD=0`. Code changes reach the API only
   through a restart by the deploy script.
3. `scripts/ops/deploy_runtime.py` is dry-run by default; `--apply` deploys.
   - It is blocked (exit 3) when:
     - a publication or collection is active, or the API cannot prove that
       one is not;
     - a oneshot unit is running;
     - the daily-publish or reconcile timer fires within 20 minutes;
     - the checkout has edits to tracked files;
     - a drop-in overrides a managed unit;
     - `pyproject.toml`, `requirements*.txt` or
       `apps/admin/package-lock.json` changed without `--deps-synced`.
   - With `--apply` it:
     - checks out the target commit;
     - import-smokes the API and the three scripts, rolling back on failure;
     - installs only the units that differ, from the target commit, then runs
       `daemon-reload`;
     - restarts the admin unit and waits for `/healthz` (exit 1 if unhealthy).
4. The reconcile unit loads `~/.config/noticiencias-reconciler/reconcile.env`
   (required, `GITHUB_TOKEN` only, mode 600). The script exits 2 when
   `--github` runs without a token, unless `--allow-anonymous` is passed.
5. One-time migration (manual, recorded in `todo.md`):
   - move the drop-in aside;
   - install the units;
   - keep the `noticiencias-serving-*` copies until the first timer runs have
     passed. Rollback is a rename plus `daemon-reload`.

## Out of scope

- Automatic dependency sync of the deploy venv / `node_modules`. The script
  stops and says what changed.
- The untracked `noticiencias-collector.service` template.
- Running the admin GUI from a build instead of `astro dev`.

## Verification

- `tests/unit/ops/test_deploy_runtime.py`:
  - unit-file parity (paths, `PYTHONPATH`, no canonical or snapshot paths,
    `SERVING_RELOAD=0`, timer→service);
  - idle detection;
  - change classification;
  - drop-in detection;
  - apply with a fake runtime (rollback, install, restart, health).
- Live:
  - a dry-run against `_deploy` before the migration (blocked by the drop-in);
  - after merge, migrate, `--apply`, start `noticiencias-webhooks-pull`
    by hand and read its journal;
  - `reconcile_publication_attempts.py --dry-run` with the new environment;
  - an import smoke of `daily_publish.py` (it has no dry-run, and running it
    opens an article PR).

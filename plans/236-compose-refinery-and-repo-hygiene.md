# Plan 236: Fix Docker Refinery profile, remove tracked temp_* debris, dead tomli fallbacks, and except-pass violation

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6cb1462c..HEAD -- docker-compose.yml Dockerfile scripts/verify_fix.py noticiencias/config_manager.py scripts/security_gate.py docs/RUNBOOK_LOCAL_DEV.md`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P3
- **Effort**: S–M
- **Risk**: LOW
- **Depends on**: none
- **Category**: tech-debt / dx / docs
- **Planned at**: commit `6cb1462c`, 2026-12-04

## Why this matters

Several small operational and hygiene defects remain in the backend repository:

1. **Broken Compose `app` profile (`docker-compose.yml:7-16`)**: the `refinery` service runs `python -m streamlit run apps/refinery/admin_panel.py` using `Dockerfile`, which installs `requirements.lock` and `requirements-security.lock`, NOT `requirements-refinery.lock` (where `streamlit` is pinned).
2. **Tracked Feb 2026 temp debris**: four directories (`temp_auditor_regressions/`, `temp_bench_data/`, `temp_proof_data/`, `temp_val_final/` — 10 JSON files) are tracked in git.
3. **Governance & deptry hygiene**: `scripts/verify_fix.py:33-34` uses `except Exception: pass` (explicitly forbidden by `AGENTS.md`), and `noticiencias/config_manager.py:21-24` + `scripts/security_gate.py:14-17` keep dead Python <3.11 `import tomli` fallbacks on Python 3.13 (triggering `make deps-check` `DEP003`).
4. **Over-scoped R2 token doc (`docs/RUNBOOK_LOCAL_DEV.md:170`)**: clarify minimum read/list R2 permissions for `reconcile_reader_reports.py` (C15).

## Current state

- `docker-compose.yml:7-16`:

```yaml
  refinery:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: noticiencias-refinery
    command: sh -c "python -m streamlit run apps/refinery/admin_panel.py --server.port 8501 --server.address 0.0.0.0"
```

- `scripts/verify_fix.py:30-35`:

```python
        for t in tables:
            try:  # noqa: SIM105
                cursor.execute(f"DELETE FROM {t}")  # nosec
            except Exception:
                pass
```

- `noticiencias/config_manager.py:21-24` & `scripts/security_gate.py:14-17`: `try: import tomllib except ModuleNotFoundError: import tomli as tomllib` — `pyproject.toml:6` requires `requires-python = ">=3.13"`, so `tomllib` is always in stdlib.
- Tracked `temp_*` files (verified via `git ls-files`): 10 JSON files under `temp_auditor_regressions/`, `temp_bench_data/`, `temp_proof_data/`, `temp_val_final/`.
- `AGENTS.md` §"Safe entry points": `apps/refinery/` is kept as a legacy fallback (do NOT delete `apps/refinery/`); `make inventory-check` may need `make inventory-refresh` if tracked files are removed.

## Commands you will need

| Purpose | Command | Provenance | Expected on success |
| --- | --- | --- | --- |
| Lint | `make lint` | executed | exit 0 |
| Docs check | `make docs-check` | executed | exit 0 (15 docs) |
| Deps check | `make deps-check` | executed | `tomli` DEP003 entries gone |
| Inventory check | `make inventory-check` | declared | exit 0 |
| Type + tests | `make type` | declared | exit 0 (on committed tree) |

## Scope

**In scope**:

- `docker-compose.yml`, `Dockerfile`, and `.dockerignore` (the lockfile must be
  explicitly admitted to the isolated build context)
- `scripts/verify_fix.py`
- `noticiencias/config_manager.py`
- `scripts/security_gate.py`
- `docs/RUNBOOK_LOCAL_DEV.md` (R2 read/list permission note)
- `git rm -r temp_auditor_regressions temp_bench_data temp_proof_data temp_val_final` (only after verifying zero test/script references)
- `audit/00_inventory.json` (only if `make inventory-check` requires refresh after file removals)

**Out of scope**:

- Do NOT remove `apps/refinery/` (explicitly kept as legacy fallback per `AGENTS.md`).
- Do NOT touch `requirements*.lock` files.
- Do NOT touch PostgreSQL compose config (Plan 046 REJECTED).

## Git workflow

- Branch: `advisor/236-compose-refinery-and-repo-hygiene`
- Commit style: conventional commits (e.g. `chore(hygiene): fix refinery compose target, drop tomli fallbacks and temp dirs`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 0: Establish a green baseline

Run:

```bash
make lint && make docs-check
grep -rnE "temp_auditor_regressions|temp_bench_data|temp_proof_data|temp_val_final" tests/ scripts/ news_collector/ docs/ || true
```

**Verify**: lint and docs-check exit 0; confirm zero code/test references to the 4 `temp_*` directories (if any test references them, STOP and report).

### Step 1: Align `docker-compose.yml` `refinery` service with `requirements-refinery.lock`

1. Inspect `Dockerfile` to see its existing stages and `requirements*.lock` installs.
2. Add a dedicated multi-stage `FROM base AS refinery` target in `Dockerfile` that installs `requirements-refinery.lock` (`--no-deps --require-hashes`), leaving the default stage untouched, and point `docker-compose.yml`'s `refinery` service at `target: refinery` (keeping `profiles: ["app"]`).
3. Add only `requirements-refinery.lock` to `.dockerignore`'s root allowlist so the stage can copy its lockfile without widening the rest of the build context.

**Verify**: `docker compose config --quiet` (if Docker is installed) or YAML parse via `.venv/bin/python -c "import yaml; yaml.safe_load(open('docker-compose.yml'))"` exits 0.

### Step 2: Remove dead `tomli` fallbacks and fix `except Exception: pass`

1. In `noticiencias/config_manager.py:21-24` and `scripts/security_gate.py:14-17`, replace the `try/except` block with plain `import tomllib`.
2. In `scripts/verify_fix.py:30-35`, replace `except Exception: pass` with `except sqlite3.OperationalError as err: logger.warning("Skipping table %s during reset: %s", t, err)`.

**Verify**:

- `make deps-check` no longer reports `DEP003 'tomli'` (check exit output).
- `grep -rn -A 1 "except Exception" scripts/verify_fix.py` returns 0 matches.

### Step 3: Remove tracked `temp_*` directories & clarify R2 permissions in runbook

1. Run `git rm -r temp_auditor_regressions temp_bench_data temp_proof_data temp_val_final`.
2. In `docs/RUNBOOK_LOCAL_DEV.md` under "Reader report reconciliation", explicitly note that `CLOUDFLARE_R2_API_TOKEN` only needs **Object Read / List** permission on `noticiencias-reports` (no write permission required).
3. Run `make inventory-check`; if it flags the removed `temp_*` paths, run `make inventory-refresh` and re-verify `make inventory-check`.

**Verify**: `make lint && make docs-check && make inventory-check` → all exit 0.

### Step 4: Commit and run full verification

Commit on your branch and run `make lint && make docs-check && make type`.

**Verify**: all commands exit 0.

## Test plan

- Existing unit tests for `config_manager` and `security_gate`: `.venv/bin/pytest tests/ -k "config_manager or security_gate"` → all pass.
- Verification: `make lint && make docs-check && make type` → exit 0.

## Done criteria

- [ ] `docker-compose.yml` `refinery` service targets a stage with `requirements-refinery.lock`, which is admitted through `.dockerignore`
- [ ] `make deps-check` reports zero `tomli` DEP003 warnings
- [ ] `scripts/verify_fix.py` has no `except Exception: pass`
- [ ] `git ls-files temp_auditor_regressions temp_bench_data temp_proof_data temp_val_final` returns 0 lines
- [ ] `docs/RUNBOOK_LOCAL_DEV.md` documents minimum R2 read/list permission
- [ ] `make lint && make docs-check && make inventory-check && make type` exits 0 on committed tree
- [ ] `git diff --name-only main...HEAD` lists only in-scope files (plus `plans/README.md`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back if:

- Any test, script, or active doc references any of the four `temp_*` directories.
- `Dockerfile` build fails when adding the `refinery` target due to missing OS build deps for `pandas`/`streamlit` wheels.

## Maintenance notes

- Once `apps/admin/` fully replaces `apps/refinery/` (owner decision), both the `refinery` Docker target and `apps/refinery/` can be retired together.
- **Deferred:** Resolving remaining advisory `deptry` entries (`spacy`, `psutil`, `piptools`, `ruamel`) — optional/dev-script imports that do not affect runtime.

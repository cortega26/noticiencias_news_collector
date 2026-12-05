# Plan 236 verification

## Pre-change evidence

- `make lint` and `make docs-check` passed with the existing Python 3.13 venv.
- `make deps-check` reported six baseline dependency notices, including the two
  planned `tomli` DEP003 findings.
- The exact reference scan was empty; `git ls-files` found ten JSON files in
  the four named `temp_*` directories.
- Compose config parsed with `POSTGRES_PASSWORD=fixture`; Docker warned that the
  existing top-level `version` key is obsolete.
- The first isolated target build showed `.dockerignore` excludes the refinery
  lockfile. The plan was expanded to allow only that lockfile before retrying.

## Regression and configuration evidence

- `POSTGRES_PASSWORD=fixture docker compose config --quiet`: passed. Compose
  reports the pre-existing obsolete top-level `version` warning.
- `docker compose build refinery`: passed. The image installed the complete
  hash-pinned `requirements-refinery.lock`; no pandas/Streamlit system-build
  dependency failure occurred.
- `docker compose build collector`: passed on the default Dockerfile target.
- `pytest -q tests/unit/scripts/test_verify_fix.py`: 1 passed.
- `pytest --no-cov -q tests/ -k 'config_manager or security_gate'`: 80 passed,
  5037 deselected.
- `make deps-check`: the two `tomli` DEP003 findings are gone. Four unrelated
  advisory findings remain (`spacy`, `psutil`, `piptools`, `ruamel`).
- `make lint`, `make docs-check`, and `make inventory-check`: passed. The
  inventory was refreshed only after the checker identified the four removed
  directories; the final check reported zero drift.
- `git diff --check`: passed.

## Final checks

- The first full suite exposed a test fragility: the new regression depended on
  `caplog` observing a module logger after unrelated tests changed global
  logging state. The test now spies on the specific `logger.warning` call,
  which directly verifies the behavior under test without depending on global
  handler configuration.
- Focused regression after that correction: `pytest -q
  tests/unit/scripts/test_verify_fix.py` → 1 passed.
- Re-run of `make type` outside the sandbox: mypy passed for all 3 configured
  source files; pytest completed with 4740 passed, 41 skipped, 193 deselected,
  and 5 warnings in 165.00s. Coverage ratchet passed at 90.59% against an
  88.44% baseline.
- TestClient-based suite gates are run outside the sandbox because sandboxed
  asyncio cross-thread wakeups hang; this is an execution-environment limit,
  not a test failure.
- Bandit completed with exit 0 (the repository's existing comment parser emits
  advisory warnings).
- Post-format `make lint docs-check inventory-check deps-check`: passed. Deptry
  reports only the same four unrelated advisory findings (`spacy`, `psutil`,
  `piptools`, `ruamel`); neither `tomli` finding returned.
- `make semgrep-audit` using the already-installed security venv: passed with
  seven advisory findings, all in unchanged migration/model files, none in
  Plan 236's changed paths.
- The local implementation commit is `015a9ef6` on
  `advisor/236-compose-refinery-and-repo-hygiene`; this follow-up correction
  will amend that local commit before recording the final ledger status.

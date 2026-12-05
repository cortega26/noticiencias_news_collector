# Plan 236 implementation

## Status

- [x] Read backend governance and the full audit plan.
- [x] Confirm the isolated branch starts at clean base 6cb1462c.
- [x] Run the baseline checks and exact temporary-path reference scan.
- [x] Validate the Compose stage and lock-install behavior; build both `refinery` and the default `collector` target.
- [x] Admit only `requirements-refinery.lock` into the Docker build context after the build exposed the existing deny-all pattern.
- [x] Remove only approved dead fallbacks and exception suppression.
- [x] Add a real SQLite regression for logged `OperationalError` and continued reset.
- [x] Remove the four tracked directories after confirming zero references.
- [x] Document least-privilege R2 read/list access.
- [x] Verify inventory, lint, docs, deps, focused tests, full `make type`, Bandit, and Semgrep; record unrelated advisory findings.
- [x] Review the scoped diff and confirm no unrelated files are changed.
- [x] Commit only Plan 236 files in the isolated branch.

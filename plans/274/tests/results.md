# Plan 274 — Verification Results

Date: 2027-01-02

## Targeted suite

`pytest tests/unit/editorial/test_scientific_notation.py
tests/unit/editorial/test_source_integrity.py
tests/unit/editorial/test_editorial_publication_artifact.py -q -p no:randomly -o addopts=`

Result: **95 passed**.

## Editorial unit suite

`pytest tests/unit/editorial -q -p no:randomly -o addopts=`

Result: **958 passed, 1 skipped**.

## Full unit suite (unit profile)

`pytest tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf
-m "not e2e and not perf" --no-cov -q -p no:randomly -o addopts=`

Result: **5205 passed, 41 skipped, 201 deselected**.

## Static and repository gates

- `tools/check_makefile_tabs.py Makefile` — OK.
- `black --check .` — 832 files unchanged.
- `isort --settings-path=pyproject.toml --check-only --diff .` — OK.
- `ruff check .` — all checks passed.
- `lint-imports` — 1 contract kept, 0 broken.
- `pytest tests/unit/system/test_d1_pipeline_boundaries.py --no-cov` — 3 passed.
- `pytest -c tools/ci/pytest_contracts.toml --rootdir=.` — 322 passed, 1 skipped
  (frontend fixture unavailable in the backend worktree), coverage 91.83%.
- `scripts/validate_plans_ledger.py` — OK.
- `scripts/check_doc_drift.py` — OK (15 docs).
- `scripts/check_doc_review.py` — OK (no protected paths changed).
- `scripts/generate_inventory.py --compare-to audit/00_inventory.json` — only
  pre-existing `make_targets` drift in `deploy-runtime` description (present on
  unmodified `origin/main`); no inventory drift from this plan's files.

## Frontend companion (separate repository PR)

- `npx vitest run tests/scientific-notation.test.ts tests/social/content.test.ts
  tests/social/manifest.test.ts tests/social/publish-cli.test.ts` — 112 passed.
- `npx eslint` on changed JS/test files — clean.
- `npm run typecheck` — 0 errors (6 pre-existing hints).
- `npm run format:check` — all matched files formatted.
- `npm run check:frontmatter-dates`, `check:content-quality`,
  `check:editorial-fields`, `check:slug-quality`, `check:tags`,
  `check:translation-residue`, `check:doc-drift` — all passed.
- Full `npm run test:audit` — 1219 passed, 1 pre-existing failure in
  `tests/article-hero-rendering.test.ts` because local `dist/` predates the
  2026-12-27/28 articles (CI builds before running audit).

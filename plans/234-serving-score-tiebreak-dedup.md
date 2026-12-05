# Plan 234: Deduplicate serving article queries on tied ScoreLog.calculated_at timestamps

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6cb1462c..HEAD -- news_collector/serving/api.py tests/perf/test_serving_api_perf.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S–M
- **Risk**: MED
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `6cb1462c`, 2026-12-04

## Why this matters

Three serving endpoints in `news_collector/serving/api.py` (`list_ranked_articles` at line 1467, plus the admin triage/detail queries at lines 1718 and 1835) join `ScoreLog` using a `GROUP BY article_id` subquery on `func.max(ScoreLog.calculated_at)` alone. When two `ScoreLog` rows for the same article share an identical `calculated_at` timestamp (e.g., rapid re-scoring or SQLite second-granularity timestamps), the join fans out and emits duplicate rows for the same article (`[1, 1, 2]`), breaking cursor pagination and counts.

## Current state

- `news_collector/serving/api.py:1464-1474` (and analogous blocks at lines `1715-1725` and `1832-1842`):

```python
latest_log_subquery = (
    session.query(
        ScoreLog.article_id.label("article_id"),
        func.max(ScoreLog.calculated_at).label("latest_calculated"),
    )
    .group_by(ScoreLog.article_id)
    .subquery()
)
```

- **Performance constraint (Plan 045 — MUST preserve)**: `tests/perf/test_serving_api_perf.py` enforces a structural perf gate on `/v1/articles` (statement count ≤ 1, payload ≤ 32 KB, contract stable). Any tie-breaker MUST stay within a **single SQL statement** and must not introduce N+1 queries or regress the structural perf tests.

## Commands you will need

| Purpose | Command | Provenance | Expected on success |
| --- | --- | --- | --- |
| Lint | `make lint` | executed | exit 0 |
| Perf structural gate | `.venv/bin/pytest tests/perf/test_serving_api_perf.py` | declared | all pass (statement count ≤ 1) |
| Serving tests | `.venv/bin/pytest tests/ -k "serving or admin_api"` | declared | all pass |
| Boundaries + type | `make test-boundaries && make type` | declared | exit 0 (on committed tree) |

## Scope

**In scope**:

- `news_collector/serving/api.py`
- Serving unit/integration test file covering `/v1/articles` and admin triage/detail (add a regression test for tied `ScoreLog.calculated_at`)

**Out of scope**:

- Do NOT add Alembic schema migrations or new DB indexes (Plan 045 measured and rejected a DESC score index).
- Do NOT change any HTTP response schema or `apps/admin/openapi.json`.

## Git workflow

- Branch: `advisor/234-serving-score-tiebreak-dedup`
- Commit style: conventional commits (e.g. `fix(serving): break ScoreLog.calculated_at ties deterministically by id`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 0: Establish a green baseline

Run `make lint` and `.venv/bin/pytest tests/perf/test_serving_api_perf.py`.

**Verify**: both exit 0.

### Step 1: Extract a single-winner latest-ScoreLog subquery helper in `news_collector/serving/api.py`

1. Inspect all three sites (`api.py:1467`, `1718`, `1835`) to confirm how each joins `score_log_alias` onto `latest_log_subquery`.
2. Build a small helper `_latest_score_log_subquery(session)` that selects **exactly one** winning `ScoreLog.id` per `article_id` ordered by `(calculated_at DESC, id DESC)` — for example, a grouped subquery for `(article_id, max(calculated_at))` joined to `ScoreLog` to take `func.max(ScoreLog.id).label("latest_id")` per `article_id`, and then outer-joining `score_log_alias` on `score_log_alias.id == latest_subq.c.latest_id`.
3. Use this helper at all three sites (`1467`, `1718`, `1835`) so every query guarantees ≤ 1 `ScoreLog` row per `Article` in a single SQL statement.

**Verify**: `.venv/bin/pytest tests/perf/test_serving_api_perf.py` → all pass (statement count still ≤ 1).

### Step 2: Add tied-timestamp regression tests

Add a SQLite-backed regression test inserting one `Article` with **two** `ScoreLog` rows having the **exact same** `calculated_at` timestamp (and different `id` / score details), plus a second article, and assert:

- `GET /v1/articles` returns each `article_id` exactly once (no `[1, 1, 2]` duplication) and uses the higher `ScoreLog.id`.
- The admin triage list and article detail endpoints likewise return one row per article and deterministically pick the higher `ScoreLog.id`.

**Verify**: `.venv/bin/pytest tests/ -k "serving or admin_api"` → all pass, including the new tie-break tests.

### Step 3: Commit and run gates

Commit on your branch and run `make lint && make test-boundaries && make type`.

**Verify**: all commands exit 0.

## Test plan

- Regression test in the existing serving API test suite covering tied `ScoreLog.calculated_at` on `/v1/articles`, admin triage queue, and article detail.
- Structural perf gate: `tests/perf/test_serving_api_perf.py` passes unchanged.

## Done criteria

- [x] All three `ScoreLog` latest-row joins in `news_collector/serving/api.py` select a single winning row per `article_id` by `(calculated_at, id)`
- [x] Tied-timestamp regression test passes with zero duplicate article IDs
- [x] `tests/perf/test_serving_api_perf.py` passes (statement count ≤ 1)
- [x] `make lint && make test-boundaries && make type` exits 0 on the final implementation tree
- [x] The isolated commit contains only serving code/tests and this plan; unrelated pre-existing plan-index changes were preserved
- [x] The canonical `plans/README.md` status row is updated after the isolated commit

## STOP conditions

Stop and report back if:

- `tests/perf/test_serving_api_perf.py` fails on statement count or query shape.
- `make admin-contracts-check` reports any OpenAPI drift (this change must be wire-identical).

## Maintenance notes

- If `news_collector/serving/api.py` is later split into domain routers (Plan 060 Phase 7), keep `_latest_score_log_subquery` shared across the public articles router and admin triage router.
- **Deferred:** Re-running the 100k-row latency benchmark (`scripts/benchmark_serving_api.py`) — optional unless production DB approaches 100k articles.

## Execution record

- Added tied-timestamp regressions before implementation. Both failed on the
  original fan-out: the public article appeared twice, and the admin list
  returned duplicate IDs. The regressions assert the higher `ScoreLog.id`
  supplies the score explanation and admin detail score.
- Added `_latest_score_log_subquery(session)`: group by latest timestamp, then
  choose the maximum ID among rows at that timestamp. All three route queries
  join the winning ID in their existing single SQL statement.
- The public regression also inserts an unscored control article and asserts
  the full returned ID list is unique, preserving articles without ScoreLogs.
- This file and the serving changes are isolated from unrelated pre-existing
  plan-index WIP in the checkout; the canonical index is updated after the
  implementation commit is finalized.
- All TestClient-based checks run outside the sandbox: sandboxed asyncio
  cross-thread wakeups hang even for a minimal local TestClient request.
- Verification on the final code/test tree: `make lint`, `make test-boundaries`,
  and `make admin-contracts-check` passed; the structural performance suite
  passed 7/7; `tests/ -k 'serving or admin_api'` passed 364/364; and `make type`
  passed with 4739 tests, 41 skipped, 195 deselected, 6 warnings, plus the
  coverage ratchet at 90.59% against an 88.44% baseline.
- `git diff --check` passed. The 100k-row latency benchmark remains deferred as
  specified because the gate only required the existing 10k/30k structural
  workload.

# Plan 233: Fix substring URL and DOI matching in source_integrity.ground_sources

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6cb1462c..HEAD -- news_collector/editorial/source_integrity.py tests/unit/editorial/test_source_integrity.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `6cb1462c`, 2026-12-04

## Why this matters

`ground_sources()` in `news_collector/editorial/source_integrity.py` enforces Plan 211's editorial integrity rule that every cited source must appear literally in the ingested evidence. Today, it builds a single space-joined string `evidence_norm` and checks `_norm_url(url) in evidence_norm`, plus `doi in evidence.lower()`. Because both are raw substring checks, a fabricated URL that happens to be a prefix of a real ingested URL (or a truncated DOI that is a prefix of a real DOI) passes grounding unchecked.

## Current state

- `news_collector/editorial/source_integrity.py:87-122`:

```python
def _is_grounded(
    url: str, *, primary: str | None, evidence_norm: str, evidence: str
) -> bool:
    if primary and _norm_url(url) == primary:
        return True
    if _is_homepage(url):
        return False
    if _norm_url(url) in evidence_norm:
        return True
    doi = _doi_of(url)
    return doi is not None and doi in evidence.lower()
...
    primary = _norm_url(source_url) if source_url else None
    evidence_norm = " ".join(
        _norm_url(m.group(0).rstrip(_TRAILING_PUNCT))
        for m in re.finditer(r"https?://[^\s\"'<>)\]]+", evidence_text)
    )
```

- `tests/unit/editorial/test_source_integrity.py` owns unit tests for `ground_sources`.
- `news_collector/editorial/` is a pure policy package (`make lint-imports` forbids network/collector imports).

## Commands you will need

| Purpose | Command | Provenance | Expected on success |
| --- | --- | --- | --- |
| Lint | `make lint` | executed | exit 0 |
| Import boundaries | `make lint-imports` | executed | 1 kept, 0 broken |
| Focused tests | `.venv/bin/pytest tests/unit/editorial/test_source_integrity.py` | declared | all pass |
| Type + coverage ratchet | `make type` | declared | exit 0 (on committed tree) |

## Scope

**In scope**:

- `news_collector/editorial/source_integrity.py`
- `tests/unit/editorial/test_source_integrity.py`

**Out of scope**:

- Do NOT alter date validation (`SOURCE_DATE_MAX_AGE_DAYS`), homepage rejection (`_is_homepage`), or primary-source fallback addition.
- Do NOT alter operator-supplied source handling outside `_is_grounded` / `ground_sources`.

## Git workflow

- Branch: `advisor/233-source-integrity-exact-grounding`
- Commit style: conventional commits (e.g. `fix(editorial): require exact URL and delimited DOI matches in ground_sources`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 0: Establish a green baseline

Run `make lint` and `.venv/bin/pytest tests/unit/editorial/test_source_integrity.py`.

**Verify**: both exit 0.

### Step 1: Replace substring matching with exact normalized URL set & delimited DOI set

In `news_collector/editorial/source_integrity.py`:

1. Build `evidence_urls: frozenset[str]` as the set of `_norm_url(m.group(0).rstrip(_TRAILING_PUNCT))` extracted from `evidence_text`.
2. Build `evidence_dois: frozenset[str]` by extracting complete DOIs from `evidence_text` (e.g. `r"(?<![0-9A-Za-z._/-])(10\.\d{4,9}/[^\s\"'<>)\]]+)"`, stripping trailing punctuation `_TRAILING_PUNCT` and lowercasing) PLUS `_doi_of(u)` for every URL extracted from `evidence_text`.
3. Update `_is_grounded` to check:
   - `norm in evidence_urls` (exact normalized URL membership, NOT substring in a joined string).
   - `doi is not None and doi in evidence_dois` (exact delimited DOI membership, NOT `doi in evidence.lower()`).

**Verify**: `.venv/bin/pytest tests/unit/editorial/test_source_integrity.py` → all existing tests pass.

### Step 2: Add regression tests

In `tests/unit/editorial/test_source_integrity.py`, add tests proving:

- A fabricated URL that is a prefix of a real ingested URL (e.g. `https://example.org/study/1` when evidence contains `https://example.org/study/12345`) is **dropped**.
- A truncated DOI that is a prefix of a real DOI (e.g. `https://doi.org/10.1038/s41586-026` when evidence contains `10.1038/s41586-026-09999-1`) is **dropped**.
- Exact normalized URL matches (including trailing-slash / scheme-case normalization) and exact delimited DOI matches (in prose with trailing period/parenthesis, or inside a URL) still **survive**.

**Verify**: `.venv/bin/pytest tests/unit/editorial/test_source_integrity.py` → all pass, including the new regression tests.

### Step 3: Commit and run gates

Commit on your branch and run `make lint && make lint-imports && make type`.

**Verify**: all commands exit 0.

## Test plan

- File: `tests/unit/editorial/test_source_integrity.py`.
- Cases: prefix-URL false positive rejected, prefix-DOI false positive rejected, exact URL & delimited DOI (with trailing punctuation) accepted.
- Verification: `.venv/bin/pytest tests/unit/editorial/test_source_integrity.py` → all pass.

## Done criteria

- [x] `evidence_norm` string-concatenation substring check is replaced by exact `frozenset` URL + delimited DOI matching
- [x] New prefix-URL and prefix-DOI regression tests pass
- [x] `make lint && make lint-imports && make type` exits 0 on committed tree
- [x] The implementation and regression tests are isolated in the plan branch
- [x] The canonical `plans/README.md` status row is updated after verification

## STOP conditions

Stop and report back if:

- Any existing editorial test legitimately relies on partial-URL prefix matching (report the test name and URL pattern before changing expectations).

## Maintenance notes

- Keep `_norm_url` and DOI extraction aligned with `news_collector/editorial/primary_sources.py` if DOI regex rules evolve.
- **Deferred:** Nothing deferred.

## Execution record

- Implementation commit: `95fb0171` on
  `advisor/233-source-integrity-exact-grounding`.
- The exact URL/DOI matching regressions pass; the focused test set passed
  19/19 with 95% coverage. The independent review finding was fixed and the
  follow-up review was clear.
- Lint, import-boundary checks, and direct mypy passed. Final full `make type`
  outside the sandbox completed with mypy success, 4742 passed, 41 skipped,
  193 deselected, 5 warnings, and the coverage ratchet at 90.59% against an
  88.44% baseline.
- TestClient-dependent suite gates ran outside the sandbox because sandboxed
  asyncio cross-thread wakeups hang; the full local suite completed normally.

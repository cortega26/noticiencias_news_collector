# Plan 232: Harden primary_source_resolver against SSRF redirects, unbounded downloads, and unencoded DOIs

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6cb1462c..HEAD -- news_collector/enrichment/primary_source_resolver.py tests/unit/editorial/test_primary_sources.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: security / bug
- **Planned at**: commit `6cb1462c`, 2026-12-04

## Why this matters

`news_collector/enrichment/primary_source_resolver.py` (added by Plan 228) fetches untrusted external article and study URLs during publication. Three defects weaken its safety and reliability:

1. **SSRF redirect bypass**: both `_page_details()` and `resolve_primary_sources()` call `validate_url_safety(url)` on the initial URL only, then invoke `requests.get(...)` with default `allow_redirects=True`. A `301`/`302` redirect to loopback or cloud-metadata IPs bypasses `validate_url_safety`.
2. **Unbounded memory download & binary HTML parse**: `requests.get(...)` runs with default `stream=False`, so `response.content[:MAX_PAGE_BYTES]` buffers the entire response body into RAM before slicing to 3 MB, and `_page_details()` passes non-HTML binary payloads (e.g., PDFs) directly into `BeautifulSoup`.
3. **Unencoded Crossref DOI path**: `_crossref()` formats `f"https://api.crossref.org/works/{doi}"` without `urllib.parse.quote(doi, safe="/")`; DOIs containing `#`, `?`, or `%` truncate or corrupt the API request.

## Current state

- `news_collector/enrichment/primary_source_resolver.py:38-88`:

```python
def _crossref(doi: str, get: Callable[..., Any]) -> dict[str, Any]:
    try:
        response = get(
            f"https://api.crossref.org/works/{doi}",
            timeout=CROSSREF_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
...
def _page_details(url: str, get: Callable[..., Any]) -> tuple[str, str]:
    """``(title, main text)`` of a linked page; empty strings on failure."""
    from bs4 import BeautifulSoup

    try:
        validate_url_safety(url)
        response = get(
            url,
            timeout=PAGE_TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        )
        if response.status_code != 200:
            return "", ""
        html = response.content[:MAX_PAGE_BYTES]
        soup = BeautifulSoup(html, "html.parser")
```

- `news_collector/enrichment/primary_source_resolver.py:108-124` has the same unvalidated redirect + non-streaming `response.content[:MAX_PAGE_BYTES]` pattern.
- `tests/unit/editorial/test_primary_sources.py` already tests `primary_source_resolver` with fake `session` objects.
- `news_collector/utils/security.py` owns `validate_url_safety(url)`.

## Commands you will need

| Purpose | Command | Provenance | Expected on success |
| --- | --- | --- | --- |
| Lint | `make lint` | executed | exit 0 |
| Import boundaries | `make lint-imports` | executed | 1 kept, 0 broken |
| Focused unit tests | `.venv/bin/pytest tests/unit/editorial/test_primary_sources.py tests/unit/logic/workflows/test_primary_source_gate.py` | declared | all pass |
| Type + coverage ratchet | `make type` | declared | exit 0 (run on committed tree!) |

## Scope

**In scope**:

- `news_collector/enrichment/primary_source_resolver.py`
- `tests/unit/editorial/test_primary_sources.py` (or a dedicated `tests/unit/enrichment/test_primary_source_resolver.py` if cleaner)

**Out of scope**:

- Do NOT modify `news_collector/editorial/primary_sources.py` (pure parser).
- Do NOT change the public return shape of `resolve_primary_sources()`.
- Do NOT touch `news_collector/utils/security.py`.

## Git workflow

- Branch: `advisor/232-primary-source-resolver-ssrf-and-bounds`
- Commit style: conventional commits (e.g. `fix(security): validate redirects and stream-bound primary source fetches`)
- Remember: `make type` runs `coverage_ratcheter.sh` against `merge-base..HEAD`, so commit before running `make type`.
- Do NOT push or open a PR unless instructed.

## Steps

### Step 0: Establish a green baseline

Run `make lint` and `.venv/bin/pytest tests/unit/editorial/test_primary_sources.py tests/unit/logic/workflows/test_primary_source_gate.py`.

**Verify**: both exit 0.

### Step 1: Add a bounded, redirect-validating `_safe_get_html` helper in `primary_source_resolver.py`

1. Define `MAX_REDIRECTS = 5` and a small helper `_safe_get_html(url: str, get: Callable[..., Any]) -> tuple[bytes, str] | None`:
   - Loop up to `MAX_REDIRECTS + 1` hops:
     - Call `validate_url_safety(current_url)` before every hop.
     - Call `get(current_url, timeout=PAGE_TIMEOUT, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}, allow_redirects=False, stream=True)` (handling fake test doubles that may not accept `stream`/`allow_redirects` only if existing tests fail — check Step 0 tests first and update test doubles cleanly if needed).
     - On `301, 302, 303, 307, 308` with a `Location` header, resolve relative redirects with `urllib.parse.urljoin(current_url, location)`, close the response, and continue the loop.
     - If redirect hops exceed `MAX_REDIRECTS`, raise `ValueError("Too many redirects")`.
     - If `Content-Type` header is present and does not indicate HTML/XHTML/text (`text/html`, `application/xhtml+xml`, `text/plain`), close the response and return `None` (avoiding parsing PDFs/images as HTML).
     - Stream chunks via `iter_content(chunk_size=16_384)` (falling back to `response.content[:MAX_PAGE_BYTES]` only if a minimal test response lacks `iter_content`) and stop once `MAX_PAGE_BYTES` is reached, always closing the response in a `finally` block.
2. Route both `_page_details()` and `resolve_primary_sources()` through `_safe_get_html`.
3. In `_crossref(doi, get)`, URL-encode `doi` with `urllib.parse.quote(doi.strip(), safe="/")`.

**Verify**: `.venv/bin/pytest tests/unit/editorial/test_primary_sources.py tests/unit/logic/workflows/test_primary_source_gate.py` → all pass.

### Step 2: Add regression tests

Add tests covering:

- A `302` redirect from a public URL to `http://127.0.0.1/admin` or `http://169.254.169.254/latest/meta-data/` is rejected before the second request is issued.
- A redirect loop exceeding `MAX_REDIRECTS` fails cleanly without hanging.
- A response streaming more than `MAX_PAGE_BYTES` stops reading at the cap instead of buffering the entire stream.
- A `Content-Type: application/pdf` response returns `("", "")` in `_page_details` without invoking BeautifulSoup on binary bytes.
- `_crossref("10.1000/abc#1?x=2", get)` requests the percent-encoded URL `https://api.crossref.org/works/10.1000/abc%231%3Fx%3D2`.

**Verify**: `.venv/bin/pytest tests/unit/editorial/test_primary_sources.py` → all pass, including all 5 new tests.

### Step 3: Commit and run repo gates

Commit your changes on the branch, then run:

```bash
make lint && make lint-imports && make type && make test-boundaries
```

**Verify**: all commands exit 0 and coverage ratchet passes on `primary_source_resolver.py`.

## Test plan

- File: `tests/unit/editorial/test_primary_sources.py` (modeled after existing resolver tests).
- Cases: SSRF redirect block, redirect cap, streaming byte cap, non-HTML `Content-Type` skip, special-character DOI percent-encoding.
- Verification: `.venv/bin/pytest tests/unit/editorial/test_primary_sources.py` → all pass.

## Done criteria

- [x] `primary_source_resolver.py` validates every redirect hop with `validate_url_safety`, enforces `allow_redirects=False`, streams up to `MAX_PAGE_BYTES`, skips non-HTML responses, and percent-encodes Crossref DOIs
- [x] `make lint && make lint-imports && make type` exits 0 on committed tree
- [x] New regression tests pass
- [x] The isolated commits contain the resolver changes and required response-fixture compatibility update
- [x] The canonical `plans/README.md` status row is updated after verification

## STOP conditions

Stop and report back if:

- `primary_source_resolver.py` no longer matches the excerpts in "Current state".
- Coverage ratchet (`make type`) fails on `primary_source_resolver.py` and cannot reach ≥90% without restructuring unrelated callers.

## Maintenance notes

- Any future HTTP fetcher added under `news_collector/enrichment/` should reuse `_safe_get_html` or `RobustRequestsClient` rather than calling `requests.get(..., allow_redirects=True)` directly.
- **Deferred:** Unifying `primary_source_resolver.py` onto `RobustRequestsClient` — kept lightweight here because Plan 228 intentionally uses an injectable `requests.Session` for single-article resolution.

## Execution record

- Original implementation commit: `9d5093cc` on
  `advisor/232-primary-source-resolver-ssrf-and-bounds`.
- The first unsandboxed full `make type` exposed one existing fixture that did
  not implement `Response.close()`, which the new streamed fetch always calls
  to release the response. Updated the mock with a no-op `close()` in follow-up
  commit `df3e36d5`; the focused test then passed.
- Final full `make type` on the isolated implementation plus fixture commit:
  mypy passed; pytest completed with 4744 passed, 41 skipped, 193 deselected,
  and 4 warnings. Coverage ratchet passed at 90.59% against an 88.44% baseline.
- Focused resolver coverage (47 tests, 94%), lint, import boundaries,
  architecture boundaries, and direct mypy passed. `make lint` also passed
  after the fixture update.
- TestClient-dependent gates ran outside the sandbox because its asyncio
  cross-thread wakeups hang in the sandbox; the full local suite completed
  normally outside it.

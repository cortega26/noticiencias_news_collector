# Plan 232 execution spec

The audit plan [`../232-primary-source-resolver-ssrf-and-bounds.md`](../232-primary-source-resolver-ssrf-and-bounds.md) is the detailed source of truth. This task folder records execution scope and verification under `docs/AGENTS.md` §0.1.

## Goal and acceptance criteria

Harden the untrusted primary-source HTML fetch path so every redirect target is checked by `validate_url_safety`, redirect handling is bounded, response reads stop at `MAX_PAGE_BYTES`, non-HTML content is not parsed as HTML, and Crossref DOI paths encode reserved characters. Preserve `resolve_primary_sources()`'s public result shape and injectable session behavior.

## Implementation scope and decisions

- Change only `news_collector/enrichment/primary_source_resolver.py` and focused tests in `tests/unit/editorial/test_primary_sources.py`.
- Add `_safe_get_html` using explicit non-following redirects, relative `Location` resolution, per-hop URL validation, bounded streaming, response closing, and an HTML/XHTML/plain-text content-type allowlist.
- Keep policy in the resolver's I/O edge; do not change `news_collector/utils/security.py` or the pure parser.
- Encode Crossref DOI path segments with `quote(doi.strip(), safe="/")`.

## Verification

- Baseline: `make lint` and focused resolver/source-gate tests.
- Regression: SSRF redirect rejection, redirect cap, byte cap, binary content-type skip, and reserved-character DOI encoding.
- Final: `make lint && make lint-imports && make type && make test-boundaries` on the committed isolated tree. Run the focused tests before commit as well.

# Plan 233 execution spec

The audit plan [`../233-source-integrity-exact-grounding.md`](../233-source-integrity-exact-grounding.md) is the detailed source of truth. This folder records execution scope and verification under `docs/AGENTS.md` §0.1.

## Goal and acceptance criteria

Prevent fabricated source URLs and truncated DOIs from passing editorial grounding because they are substrings of real evidence. Match normalized URLs and complete, delimited DOIs by exact set membership while preserving primary-source fallback, homepage rejection, date handling, and the `SourceGrounding` result shape.

## Implementation scope and decisions

- Change only `news_collector/editorial/source_integrity.py` and focused tests in `tests/unit/editorial/test_source_integrity.py`.
- Build a set of normalized URLs extracted from evidence, plus a set of complete DOIs found in prose or in those URLs.
- Keep the editorial package pure; add no I/O or cross-layer imports.
- Preserve existing URL normalization and DOI punctuation handling.

## Verification

- Baseline: `make lint` and `pytest tests/unit/editorial/test_source_integrity.py`.
- Regression: reject a prefix URL and truncated DOI; accept normalized exact URLs and complete DOI identifiers in prose and URLs.
- Final: `make lint && make lint-imports && make type` on the committed tree; record any pre-existing repository-wide gate blockers separately from this plan's focused results.

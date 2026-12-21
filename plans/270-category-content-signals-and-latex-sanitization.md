# Plan 270 — Expand Broad-Source Category Content Signals & Sanitize Inline LaTeX

- **Status:** DONE
- **Priority:** P1
- **Effort:** S
- **Depends on:** 170, 211, 228

## Problem

1. **Non-tech science articles from `technology`/`tech` feeds land under `Tecnología`:** `EditorialCategoryResolver` runs `match_content_signals()` for broad outlet labels (`BROAD_SOURCE_CATEGORIES = {"technology", "tech"}`, e.g., Wired and Ars Technica Science), but `CONTENT_CATEGORY_SIGNALS` only defines signals for `ARQUEOLOGÍA`. As a result, four published science articles — cosmology (`Dark Energy Survey` / `Lambda-CDM`), Mars atmospheric physics (`Arsia Mons`), Arctic ocean acidification, and Antarctic sea-ice salinity — fell directly into `DIRECT_CATEGORY_MAP["technology"] -> "Tecnología"`.
2. **Unrendered arXiv inline LaTeX leaks into published frontmatter:** arXiv paper titles such as `Dispu$τ$able: the high cost of a low optical depth` pass through `ground_sources()` and `primary_sources._primary_entry()` verbatim into `sources[].title`, breaking reader typography and tripping the frontend `check-editorial-fields.js` guard.

## Goals & Acceptance Criteria

- Expand `CONTENT_CATEGORY_SIGNALS` in `news_collector/editorial/categories.py` with evidence-backed two-group (`strong` + `supporting`) signal rules for `ASTRONOMÍA` and `CIENCIA` (earth/ocean/climate science), keeping `ARQUEOLOGÍA` intact and preserving `Tecnología` for genuine tech/AI/comms articles (including negative fixtures such as AI trained on climate data, satellite internet security, and lunar laser comms).
- Add pure stdlib `strip_inline_latex(text: str) -> str` in `news_collector/editorial/source_integrity.py` that strips `$...$` inline LaTeX delimiters and converts common math/Greek commands (`\tau`, `\alpha`, `\Lambda`, etc.) without touching currency figures (`$500`, `$10 millones`).
- Apply `strip_inline_latex` in `ground_sources()`, `primary_sources._primary_entry()`, and `_apply_source_integrity()` (`title`, `excerpt`, and `sources[].title`).
- Add positive and negative unit tests in `tests/unit/editorial/test_category_resolver.py` and `tests/unit/editorial/test_source_integrity.py`.

## Verification

- `make lint`
- `make type`
- `pytest tests/unit/editorial/test_category_resolver.py tests/unit/editorial/test_source_integrity.py tests/unit/editorial/test_primary_sources.py`
- `make test-contracts`
- `make quality-gate`
- `python scripts/validate_plans_ledger.py` & `make inventory-check`

## Checklist

- [x] Author Plan 270 spec and register in `plans/README.md`.
- [x] Add `ASTRONOMÍA` and `CIENCIA` two-group content signals in `news_collector/editorial/categories.py`.
- [x] Add `strip_inline_latex` in `news_collector/editorial/source_integrity.py` and wire into `ground_sources`, `primary_sources._primary_entry`, and `editorial_publication_artifact._apply_source_integrity`.
- [x] Add positive/negative regression tests in `test_category_resolver.py`, `test_source_integrity.py`, and `test_editorial_publication_artifact.py`.
- [x] Run backend validation gates (`make lint`, mypy, targeted + D1 contract tests, `make quality-gate`, `validate_plans_ledger.py`, `make inventory-check`) and update status/evidence.

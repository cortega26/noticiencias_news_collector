# Plan 271 — Route Broad & Popular-Science Feeds to EditorialClassifier with Bilingual Fallback Signals

- **Status:** DONE
- **Priority:** P1
- **Effort:** M
- **Depends on:** 170, 270

## Problem

Production audits of `noticiencias` (`src/content/posts/` cross-referenced against `data/news_v3.db`) revealed that 100 % of the 14 most recent automated articles (2026-12-10 through 2026-12-20) fell exclusively into `Ciencia`, `Tecnología`, and `Biología`, and **82.4 % (42/51)** of automated posts since September 2026 bypassed `EditorialClassifier` completely:

1. **`popular_science` / `community_science` short-circuit bug:** `EditorialCategoryResolver.resolve_category()` checks `selected_normalized not in GENERIC_CATEGORIES` instead of `GENERIC_SOURCE_CATEGORIES`. Because `metadata_category` is empty in 100 % of DB rows (`0 / 11,792`) and `DIRECT_CATEGORY_MAP` maps `"popular_science": "CIENCIA"`, **24 of 24** published articles from the 9 `popular_science` outlets (*Scientific American*, *Quanta Magazine*, *The Conversation*, *New Scientist*, *LiveScience*, *Science News*, etc.) went straight to `direct_map -> "Ciencia"`, misclassifying astronomy, health, quantum physics, and archaeology pieces.
2. **`technology`/`tech` bypasses the classifier and Plan 170/270 content signals fail on English inputs:** `EditorAgent.process_article()` invokes `resolve_category()` **before** Stage-1 translation using raw English RSS `title`/`summary`/`content`, whereas `CONTENT_CATEGORY_SIGNALS` only defines Spanish substrings (`"hielo marino"`, `"nube marciana"`, `"yacimiento"`, etc.) and only covers 3 categories (`ARQUEOLOGÍA`, `ASTRONOMÍA`, `CIENCIA`). Running `match_content_signals()` against the real English DB rows for target articles `4412`, `3941`, and `3724` returns `None`.
3. **Prompt contradiction:** Rule 9 (`CIENCIA`) in `build_editorial_classification_system_prompt()` still lists `"archaeology"`, contradicting Rule 8 (`ARQUEOLOGÍA`).

## Goals & Acceptance Criteria

- Route `GENERIC_SOURCE_CATEGORIES` (including `popular_science` and `community_science`) and non-first-party `BROAD_SOURCE_CATEGORIES` (`technology`, `tech`) through `EditorialClassifier.try_classify_article()` as the primary classifier.
- Keep zero-LLM `direct_map` for specific single-domain source/metadata labels (`space`, `medicine`, `software`, `artificial_intelligence`, `physics`, `chemistry`, `mathematics`, `archaeology`) and first-party editorial labels.
- Upgrade `CONTENT_CATEGORY_SIGNALS` in `news_collector/editorial/categories.py` to bilingual (EN + ES) two-group (`strong` + `supporting`) rules covering `ARQUEOLOGÍA`, `ASTRONOMÍA`, `SALUD`, `FÍSICA`, `QUÍMICA`, and `CIENCIA`, and use `match_content_signals()` as the deterministic fallback tier when `EditorialClassifier` declines or fails (before `DIRECT_CATEGORY_MAP` fallback).
- Remove the `"archaeology"` contradiction from Rule 9 in `news_collector/config/prompts.py` and increase classifier context snippet from `500` to `1200` chars in `news_collector/editorial/classifier.py`.
- Add comprehensive unit tests covering:
  - `popular_science`, `community_science`, and broad `technology`/`tech` routing to `EditorialClassifier`
  - Specific labels (`software`, `space`, `medicine`, `archaeology`) and first-party labels staying on `direct_map`
  - Bilingual (actual English DB titles/summaries + Spanish equivalents) `content_override` fallback for `11383`, `10901`, `4412`, `3941`, `3724`, plus `SALUD`, `FÍSICA`, `QUÍMICA`
  - Negative fixtures ensuring genuine tech/AI/bioelectronics/comms/fossil-fuel stories fall back cleanly to `Tecnología`
  - `EditorAgent` integration test (`tests/test_editor_agent.py`)

## Implementation Details

- `news_collector/editorial/categories.py`:
  - Export `is_broad_source_category()` and `requires_content_classification()`.
  - Expand `CONTENT_CATEGORY_SIGNALS` with bilingual (EN + ES) `strong`/`supporting` groups for `ARQUEOLOGÍA`, `ASTRONOMÍA`, `SALUD`, `FÍSICA`, `QUÍMICA`, and `CIENCIA`.
- `news_collector/editorial/category_resolver.py`:
  - Prefer non-empty `metadata_category` when `raw_category` is generic or broad (non-first-party).
  - Gate `direct_map` on `not requires_content_classification(selected_normalized, allow_editorial=allow_editorial)`.
  - Run `EditorialClassifier.try_classify_article()` for generic/broad sources; on `None`, run bilingual `match_content_signals()` (`resolution_method="content_override"`), then `DIRECT_CATEGORY_MAP` / `"CIENCIA"` (`resolution_method="fallback"`).
- `news_collector/editorial/classifier.py`: expand context snippet to `content[:1200]`.
- `news_collector/config/prompts.py`: remove `"archaeology,"` from Rule 9 (`CIENCIA`).
- `tests/unit/editorial/test_category_resolver.py`, `tests/unit/editorial/test_classifier.py`, `tests/test_editor_agent.py`: update and expand test coverage.

## Verification

- `make lint`
- `make type`
- `.venv/bin/pytest tests/unit/editorial/test_category_resolver.py tests/unit/editorial/test_classifier.py tests/test_editor_agent.py`
- `make test-contracts`
- `make quality-gate`
- `.venv/bin/python scripts/validate_plans_ledger.py`
- `make inventory-check`

## Checklist

- [x] Author Plan 271 spec and register in `plans/README.md`.
- [x] Update `news_collector/editorial/categories.py` with `requires_content_classification` and bilingual `CONTENT_CATEGORY_SIGNALS`.
- [x] Update `news_collector/editorial/category_resolver.py` priority ladder (direct_map for specific -> classifier for generic/broad -> bilingual content_override fallback -> direct_map/CIENCIA fallback).
- [x] Remove Rule 9 `archaeology` contradiction in `news_collector/config/prompts.py` and widen context snippet in `news_collector/editorial/classifier.py`.
- [x] Update and expand unit tests (`test_category_resolver.py`, `test_classifier.py`, `test_editor_agent.py`) including real English DB fixtures and negative controls.
- [x] Run backend validation gates (`make lint`, `make type`, targeted pytest, `make test-contracts`, `make quality-gate`, `validate_plans_ledger.py`, `make inventory-check`) and mark Plan 271 DONE.

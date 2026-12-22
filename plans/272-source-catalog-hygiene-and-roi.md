# Plan 272 — Source Catalog Hygiene, Pre-LLM Noise Filtering, Multilingual High-Signal Expansion & Automated Source ROI Audit

- **Status:** DONE
- **Priority:** P1
- **Effort:** M
- **Depends on:** 264, 271

## Problem

A full 52-day production audit of `data/news_v3.db` (2026-11-01 to 2026-12-22) across all 69 active sources revealed severe pipeline waste and disciplinary blind spots:

1. **1,466 Stage-B rejections (`content_too_short < 500 chars`) across `summary_only` feeds:** `scitechdaily` (285/285 = 100 %), `harvard_gazette` (74/74 = 100 %), `uw_madison_news` (55/55 = 100 %), `michigan_news` (7/7 = 100 %), `sciencedaily_top` (96 %), `uw_news` (95 %), `phys_org` (90 %), `medicalxpress` (89 %), and `techxplore` (87 %) were crawled hourly or every 10 minutes only to be rejected before scoring. Several (`medicalxpress`, `scitechdaily`, `deepmind_blog`) actually serve clean HTTP 200 full-text HTML without Cloudflare challenges.
2. **High LLM scoring waste (`final_score < 0.30`):** `nasa_news` crawled `breaking_news.rss` every 10 minutes (`600s`), feeding `APOD:` photo stubs and static aerodynamics glossary pages into `cognitive_scorer` (60/225 `< 0.30`). Product/newsletter feeds `aws_ml_blog` (59 % `< 0.30`, 1 hit `>= 0.75`) and `the_neuron` (48 % `< 0.30`, 1 hit `>= 0.75`) burned >300 LLM scoring calls with near-zero publishable yield.
3. **Silent dead feeds:** 4 active feeds were failing continuously (`conicet_noticias` HTTP 410 Gone, `csic_noticias` HTTP 404, `noaa_climate` 14 failures, `esa_technology` 106 failures since 2026-10-25), and `deepmind_blog` ran `scrapling_stealth` every 10 minutes with 0 ingested articles despite clean HTTP 200 RSS and HTML.
4. **Disciplinary & multilingual gaps:** `medicine` relied on a single full-text feed (`stat_news`, 66 % `STAT+:` paywall), `space` relied 95 % on noisy `nasa_news` + `space_com`, and `physics` / `archaeology` had 0 direct sources despite high-signal free open-access and multilingual (`es`, `pt`, `fr`) feeds being directly accessible via HTTP 200.

## Goals & Acceptance Criteria

- **Catalog cleanup (`news_collector/config/sources.yaml`):**
  - Switch `nasa_news` to `https://www.nasa.gov/news-release/feed/` (`tier: B`, `3600s`).
  - Switch `deepmind_blog`, `medicalxpress`, and `scitechdaily` to `content_mode: full_text`, `enrichment_strategy: http`, `headless_enabled: false` (verified HTTP 200 full-text without Cloudflare).
  - Quarantine broken/negative-ROI sources with explicit `blacklisted: true`, `blacklist_reason`, and `blacklisted_date: '2026-12-22'` (`conicet_noticias`, `csic_noticias`, `noaa_climate`, `esa_technology`, `aws_ml_blog`, `the_neuron`, `techxplore`, `michigan_news`, `harvard_gazette`, `uw_madison_news`, `uw_news`).
- **High-signal open-access & multilingual expansion (`sources.yaml` + `sources.py` + `contracts/admin.py`):**
  - Add `"physics"`, `"chemistry"`, `"mathematics"`, `"archaeology"` to `CATEGORY_CONFIG` and `AdminSourceUpsert._SOURCE_CATEGORIES`.
  - Add 13 live-verified HTTP 200 open-access / multilingual sources across `en`, `es`, `pt`, `fr`: `medrxiv`, `plos_medicine`, `paho_news_es`, `who_news`, `noirlab_es`, `esa_webb`, `aps_physics`, `archaeology_mag`, `elife`, `cen_acs`, `pesquisa_fapesp_pt`, `the_conversation_br`, `cnrs_lejournal_fr`.
- **Cheap pre-LLM noise blocklist (`news_collector/validation/validator.py`):**
  - Add deterministic blocklist rules for `^APOD:`, ephemeral watch/skywatching/telescope buying guides, and annual solstice calendar filler, with positive/negative unit tests.
- **Automated Source ROI Audit (`scripts/ops/audit_source_roi.py` + `tests/unit/test_audit_source_roi.py`):**
  - Pure evaluation core (`evaluate_source_roi`) flagging `DEAD_SOURCE`, `HIGH_REJECTION`, and `HIGH_LLM_WASTE`, plus read-only SQLite CLI with `--days` and `--json`.

## Verification

- `make lint`
- `make type`
- `.venv/bin/pytest tests/unit/test_audit_source_roi.py tests/unit/test_plan_264_wave4_pipeline_leap.py tests/test_source_config.py tests/test_config_guardrails.py tests/unit/config/test_sources_catalog_validation.py tests/unit/validation/ --no-cov -q`
- `make test-contracts`
- `make quality-gate`
- Live HTTP 200 + `feedparser` verification of every new/modified RSS URL in `sources.yaml`
- Live read-only run of `.venv/bin/python scripts/ops/audit_source_roi.py --days 60` against `data/news_v3.db`
- `.venv/bin/python scripts/validate_plans_ledger.py` & `make inventory-check`

## Checklist

- [x] Author Plan 272 spec and register in `plans/README.md`.
- [x] Extend `CATEGORY_CONFIG` (`sources.py`) and `_SOURCE_CATEGORIES` (`contracts/admin.py`) with `physics`, `chemistry`, `mathematics`, `archaeology`.
- [x] Clean existing dead/negative-ROI/misconfigured feeds and add 13 verified high-signal sources in `news_collector/config/sources.yaml`.
- [x] Add pre-LLM noise patterns to `DEFAULT_BLOCKLIST` in `news_collector/validation/validator.py` with unit tests.
- [x] Implement `scripts/ops/audit_source_roi.py` and comprehensive unit tests in `tests/unit/test_audit_source_roi.py`.
- [x] Verify all new/modified feeds live, run full backend validation gates, refresh inventory, and mark Plan 272 DONE.

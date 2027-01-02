# Plan 274 — Scientific notation normalization for published articles

- **Status:** IN_PROGRESS
- **Priority:** P1
- **Effort:** S
- **Depends on:** 270 (inline LaTeX sanitization)

## Problem

Published article titles, excerpts, bodies and metadata store chemical formulas
and unit exponents as plain ASCII (`N2O`, `CO2`, `H2O2`, `m2`, `m3`, `10^-5`).
Social networks (Facebook, LinkedIn, X, Bluesky) accept plain text only — they
do not interpret `<sub>`/`<sup>` or Markdown links in posts — so the formula
reaches readers and link cards as `N2O` instead of `N₂O`. Plan 270's
`strip_inline_latex` also drops `_`/`^` from inline LaTeX (`$CO_2$` → `CO2`)
instead of preserving the semantic script.

## Goals & Acceptance Criteria

1. Add a pure rule module `news_collector/editorial/scientific_notation.py`:
   - `format_scientific_notation(text)` converts a curated set of common
     chemical formulas/ions and unit/exponent patterns to Unicode
     sub/superscripts (`N2O` → `N₂O`, `CO2` → `CO₂`, `H2O` → `H₂O`,
     `m2` → `m²`, `m3` → `m³`, `s^-1` → `s⁻¹`, `10^-5` → `10⁻⁵`,
     `Ca2+` → `Ca²⁺`).
   - Idempotent; leaves already-Unicode scripts untouched.
   - Does not touch URLs, Markdown link destinations, inline code, fenced
     code, HTML comments/tags, or common codes/acronyms that are not formulas
     (`M72`, `AS01E`, `M87`, `DP2`, `NS1`, `COVID-19`, `G20`, `O2O`).
   - Expose `to_subscript` / `to_superscript` helpers for LaTeX script
     conversion.
2. Upgrade `strip_inline_latex` (Plan 270) to convert `_`/`^` scripts inside
   `$...$` spans to Unicode instead of deleting them (`$CO_2$` → `CO₂`,
   `$10^{-5}$` → `10⁻⁵`) while still preserving currency figures
   (`$500`, `$10 millones`).
3. Apply normalization in the final publication artifact stage
   (`editorial_publication_artifact.py`):
   - Frontmatter display fields (`title`, `excerpt`, `headlines_variants`,
     `summary_points`, `glossary`, `fact_check` labels, `why_it_matters`,
     `uncertainty_note`, `evidence_detail`, `known_points`, `open_questions`,
     `sources` titles) — never tags/slugs/URLs/DOIs.
   - Body markdown (after existing sanitization, before sealing).
   - `image_alt` in `assemble_editorial_draft`.
   - Preserve fact-check sealing: format after the gate and re-bind the
     attestation to the final formatted claims/body; publication must not fail
     because of formula formatting.
4. Tests:
   - `tests/unit/editorial/test_scientific_notation.py` covers transformations,
     idempotence, exclusions, protected spans, LaTeX scripts and numeric math.
   - Update the Plan 270 assertions in `test_source_integrity.py` and
     `test_editorial_publication_artifact.py` to expect `CO₂`.
   - Add an artifact test proving title/excerpt/body/enrichment fields are
     normalized in the serialized Markdown and fact-check seals remain valid.

## Verification

- `make lint` (or targeted `black --check`, `isort --check`, `ruff check`).
- `make type` / targeted mypy if touched files are in the checked list.
- `pytest tests/unit/editorial/test_scientific_notation.py
  tests/unit/editorial/test_source_integrity.py
  tests/unit/editorial/test_editorial_publication_artifact.py`.
- `make test-contracts`, `make test-boundaries`, `make docs-check`,
  `make plans-ledger-check`, `make inventory-check`, and relevant docs gates.
- Frontend side (separate repo/PR): shared JS formatter used by the social
  publisher, tests, pending articles updated in frontmatter/body/OG.

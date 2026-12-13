# Plan 262 — Automated Wave 2/3 Evidence Identity & Paper-vs-Hype Enrichment

- **Status:** DONE
- **Priority:** P0
- **Effort:** M
- **Depends on:** 260, 261

## Problem

Both `noticiencias` (`src/schemas/post.ts`, `PostLayout.astro`, `TrustPanel.astro`, and the new `EvidenceSnapshot.astro`) and `noticiencias_news_collector` (`news_collector/contracts/frontend_schema.py`) already define and validate six Wave 2/3 editorial-identity frontmatter fields:

- `evidence_subject_type` (`humans`, `animals`, `in_vitro`, `computational`, `observational`, `experimental`, `mixed`, `unknown`)
- `evidence_detail` (1–280 chars)
- `publication_status` (`peer_reviewed`, `preprint`, `conference`, `other`)
- `institution` (1–160 chars)
- `known_points` (0–3 items: what the study actually shows)
- `open_questions` (0–3 items: what remains unproven / open limits)

However, Stage 6 (`EditorAgent._generate_enrichment_fields`, `EnrichmentSchema`, `editorial_publication_artifact._ENRICHMENT_KEYS`, and `config/prompts.yaml::enrichment`) never requested, sanitized, or serialized any of these six fields. As a result, newly published automated articles shipped without methodological chips, without health preclinical guardrails when applicable, and without structured *Estado de la evidencia* / *Lo que muestra el estudio vs. Qué todavía no prueba* contrast blocks.

## Design

1. **Pure normalization policy (`news_collector/editorial/enrichment_evidence.py`):**
   - Pure stdlib module (zero network, DB, or I/O imports; `lint-imports` compliant).
   - Normalizes `evidence_subject_type` and `publication_status` strictly against the sealed contract enums (plus unambiguous Spanish/English equivalents), returning `None` for blank or unrecognized values instead of guessing or upgrading missing evidence.
   - Normalizes `evidence_detail` (max 280 chars) and `institution` (max 160 chars) on word boundaries.
   - Deduplicates and bounds `known_points` and `open_questions` to at most 3 non-empty strings each.
2. **Stage 6 wiring (`news_collector/components/editorial/ai_editor.py` and `editorial_publication_artifact.py`):**
   - Extend `sanitize_enrichment_payload()` and `EnrichmentSchema` with the six optional fields. Invalid or missing values are dropped cleanly so they never fail Stage 6 or block the five required V2 fields.
   - Omit empty/`None` optional fields from the returned enrichment dict to preserve backward compatibility with existing callers.
   - Include the six optional keys in `editorial_publication_artifact._ENRICHMENT_KEYS` so both Stage 6 outputs and upstream manual overrides flow through `AstroPost` validation into published frontmatter.
3. **Grounding & evidence-gate coverage (`grounding.py`, `evidence_gate.py`):**
   - Include `known_points`, `open_questions`, and `evidence_detail` in `grounding._CLAIM_FIELDS` and `evidence_gate.gate_markdown()` so ungrounded figures, acronyms, or scope claims in the new fields are caught by existing gates.
4. **Prompt upgrades (`config/prompts.yaml`):**
   - `enrichment.system`: instruct Stage 6 to emit the six optional fields strictly when explicitly supported by the article/evidence context, explicitly forbidding fabrication or guessing (`peer_reviewed` or `humans` must never be inferred when unstated).
   - `editor.system`: strengthen paper-vs-hype clarity in the body so methodological stage, sample/model scope, and real limitations appear naturally in the prose before Stage 6 extracts them.
   - Preserve 100% outlet-neutrality (no publisher prestige wording or weighting).

## Verification

- Unit tests for `news_collector/editorial/enrichment_evidence.py` covering canonical values, Spanish aliases, invalid values dropped to `None`, text capping, deduplication, and `>= 90%` line coverage.
- Unit/integration tests in `tests/unit/editorial/test_enrichment_fields.py` verifying Stage 6 parsing, sanitization, frontmatter serialization via `process_article`, and grounding/evidence-gate inspection of `known_points`/`open_questions`/`evidence_detail`.
- Full backend static & contract gates (`ruff`, `black --check`, `isort --check`, `mypy`, `lint-imports`, `validate_plans_ledger`, `check_doc_drift`, `test_frontend_schema_parity`, `test_frontend_publication_validation`).

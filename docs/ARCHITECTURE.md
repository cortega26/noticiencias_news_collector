# Backend Architecture

Status: Active and binding  
Authority: Subordinate to `docs/SOURCE_OF_TRUTH.md` and `docs/AGENTS.md`

## Purpose

This document describes the backend architecture as it exists today: package ownership, dependency direction, flow of data, and the boundaries that contributors should preserve.

It is not a target-state manifesto.

## System Map

### Boundary And Integration Layer

- `news_collector/contracts/`
  - Pydantic models and adapters for export, scoring, validation, media-independent
    editorial drafts, durable publication checkpoints, frontend publication,
    system payloads and image briefs
- `news_collector/serving/`
  - public reads, authenticated admin dispatch and frontend callbacks
- `apps/admin/`
  - current Astro admin UI, launched with `make admin`
- `apps/refinery/`
  - legacy Streamlit UI and local published-content inspection helpers

### Ingestion And External I/O

- `news_collector/collectors/`
- `news_collector/enrichment/`
- `news_collector/infrastructure/`

These packages own network I/O, provider integration, feed parsing, and external-service interaction.

### Policy And Decision Logic

- `news_collector/scoring/`
- `news_collector/validation/`
- `news_collector/taxonomy/`
- `news_collector/editorial/`
- `news_collector/reranker/`
- `news_collector/components/editorial/`

These packages own rules, heuristics, editorial decisions, and decision-support behavior.

### Orchestration And Workflows

- `news_collector/system/`
- `news_collector/logic/workflows/`
- `news_collector/components/publishing/`

These packages coordinate flow, retries, publication steps, reporting, and GitHub-facing publication actions.

### Persistence And Support Layers

- `news_collector/storage/`
- `news_collector/monitoring/`
- `news_collector/observability/`
- `news_collector/perf/`
- `news_collector/utils/`

## Dependency Direction

Preferred dependency direction is inward toward contracts, policy, and persistence boundaries:

- ingestion and UI edges depend inward
- orchestration composes collaborators
- storage owns database concerns
- policy modules stay runnable without network or UI state when possible
- contracts define stable shapes at subsystem boundaries

Specific rules:

- `system/` should coordinate, not author business rules
- `contracts/` should validate and map, not perform I/O
- `storage/` should own writes and DB-specific behavior
- `serving/` owns public reads and authenticated dispatch; state transitions stay in workflows/storage
- `apps/refinery/` should not become an alternate contract-definition layer

## Current End-To-End Flow

### Collection And Storage

1. `scripts/run_collector.py` bootstraps the system.
2. collectors fetch source content and normalize raw payloads.
3. contracts validate ingress shapes where boundaries are sealed.
4. storage persists candidate articles.
5. reporting/export surfaces produce ranked/exportable payloads.

### Refinery And Publication

1. The Astro admin dispatches publication through the API and `publication_run_workflow.py`; legacy `apps/refinery/main.py` also loads export artifacts.
2. `news_collector/logic/workflows/refinery_engine.py` prepares and validates a
   media-free `EditorialDraft`, then persists it with source input, fingerprint
   and canonical identity through `storage/publication_checkpoint_repository.py`.
3. Image resolution follows editorial preparation. Unresolved images park the
   original run in `waiting_for_image`, releasing the queued/running slot.
   Other articles continue. Once media is ready, assembly validates `AstroPost`
   before writing to the sibling frontend repo's `src/content/posts/`.
4. After PR creation, the backend records publication state as `PR_CREATED`.
5. Optional auditor work runs after PR creation and records audit metadata; pre-PR editorial/fact checks are separate. `EditorAgent` resolves separate per-stage provider chains (`translation`, `editing`, `technical_critic`, `editorial_critic`, `headlines`, `headline_critic`, `enrichment`, plus an independent `fact_check` verifier) configured via `[llm.purpose_chains]` and `[gemini.purposes]` in `config.toml`.
6. Frontend callbacks can complete/reject matching publication attempts; missing IDs do not infer affected articles. See `docs/PIPELINE_CONTRACTS.md`.

The serving lifecycle resumes ready image waits at startup, after uploads,
after workers finish and every 15 seconds. CAS claims and the existing DB
single-flight index arbitrate dispatch; shutdown stops the reconciler and
joins dispatched threads. Recovery uses saved source snapshots and reuses
unchanged editorial drafts without LLM calls, including after candidate-export
replacement. Terminal batch siblings keep their outcomes. Changed editorial
inputs/configuration invalidate the fingerprint; media-only changes do not.

`image_briefs.py` owns staged-asset validation: approved origin, actual decode,
hash and dimensions. Pillow is a base runtime dependency; generation remains
an active-session Codex `imagegen` workflow rather than a server-side provider.
Apply migration `f190a1b2c3d4` before compatible code; downgrade refuses pending
image waits and must preserve checkpoints. See the migration/rollback section
of `docs/PIPELINE_CONTRACTS.md`.

### API Serving

1. `news_collector/serving/api.py` exposes read-oriented ranked article endpoints.
2. Query parameters are validated with Pydantic models.
3. Pagination is cursor-based and deterministic by score, collected timestamp, and ID.
4. Plan 177 / 060 Phase 7: admin routes are extracted by bounded domain as
   routers. `serving/admin_images.py` is the first — it owns the three
   image-brief routes and their upload helpers, and exposes
   `build_router(verify_admin_token)`; `create_app` mounts it with
   `app.include_router(...)`. The factory parameter avoids an
   `api.py` ↔ router import cycle, and future splits (sources, config,
   analytics) should follow the same shape with no wire change.

## Contract Boundaries That Matter Most

- export artifact consumed by Refinery: `news_collector/contracts/export.py`
- scoring boundary: `news_collector/contracts/scoring.py`
- validation boundary: `news_collector/contracts/validation.py`
- frontend publication mirror: `news_collector/contracts/frontend_schema.py`
- backend-only editorial work and recovery: `contracts/editorial_draft.py`,
  `contracts/publication_checkpoint.py`, `contracts/publication_checkpoint_adapters.py`
- raw/export-to-contract mapping: `news_collector/contracts/adapters.py`

## Deliberately Custom Surfaces (plan 057 — keep decisions)

These are bespoke by design, with a documented reason. Do not re-flag them
as "reinvented wheels" in future audits.

- **Webhook callback transport** (`contracts/webhook.py`, `serving/api.py`,
  `serving/webhook_handler.py`): the frontend deploy has no native "notify
  my backend" hook, so the envelope + bearer auth + `refinery_id` matching
  is a deliberate cross-repo API (plan 021). The envelope is versioned; the
  auth uses constant-time Bearer-token comparison (not payload HMAC signing); the frontend secret never
  appears in code/logs/docs.
- **Ranked API query + health tracking** (`serving/api.py`, `diagnostics.py`):
  plan 045 measured and rejected an index (the `coalesce()` ORDER BY is
  un-indexable and a DESC index measured 2.3x slower at 100k rows); the
  health-table semantics were fixed in plan 021. No standard library
  replaces these domain-specific reads.
- **`refinery_manifest.json`** (`target_repo_writer.py`): an index mapping
  `refinery_id -> filename`, answering a question git history cannot
  (git gives filenames, not the id->file correlation without scanning every
  post's frontmatter). It is O(1) with a self-healing O(n) slow-scan
  fallback — losing it degrades to a rebuild, never a failure (plan 057
  Step 3).
- **`isort` is the sole import-order authority**: ruff's I rules are
  deliberately NOT enabled (pyproject `select`); the two tools cycled
  forever on intra-function imports (2026-08-12). This is a config
  decision, not an accident.

## Current Technical Debt That The Docs Must Not Hide

### `RefineryEngine` is decomposition in progress

`news_collector/logic/workflows/refinery_engine.py` retains the per-article
stage orchestration and the editorial-policy gate. The extracted owners are:

- file I/O + manifest: `target_repo_writer.py`
- image resolution/download: `image_handler.py` (+ `image_briefs.py`)
- Git branch/PR + publishing recovery: `pr_orchestrator.py`
- canonical identity/slug: `publication_identity.py`
- publication-attempt JSON artifacts: `publication_attempts.py` (plan 060 Phase 7a)
- optional post-PR auditor lifecycle: `audit_scheduler.py` (plan 060 Phase 7a)
- branch → write → validate → commit/push → PR:
  `target_repo_publication.py` (plan 060 Phase 7b)

`process_single_article` dispatches checkpoint-aware preparation/resume or the
legacy path over named stage methods
(`_apply_contract_guard`, `_attempt_publishing_recovery`, `_resolve_identity`,
`_refine_article`, `_enforce_publication_gates`, `_resolve_article_image`,
`_publish_to_target_repo`) sharing a `_PublicationRun` state holder; the
publish tail delegates to `TargetRepoPublicationWorkflow`. Remaining debt: the
editorial-policy enforcement/logging and policy-integrity bootstrap still live
in the engine (Phase 7c), and the `EditorAgent` typed-stage extraction plus the
admin route split are the rest of Phase 7. Contributors should avoid making it
broader and should prefer extracting narrower collaborators when touching
adjacent functionality.

### Publication identity is strong but not perfect

The workflow reuses database or file-based identity when available, but it still falls back to `collected_date` when `published_date` is missing, and quarantines the article (`UndatedArticleError`) rather than inventing a date when neither exists (plan 058). Documentation should treat the `published_date`/`collected_date` fallback as bounded compatibility debt, not as perfect determinism — but there is no remaining non-deterministic path.

### Legacy entrypoints still exist

The deprecated `main.py` entrypoint has been removed (previously a compatibility wrapper). Older workflows and schema-version compatibility code remain in the repo. They are part of the current support surface and should be documented as legacy compatibility, not erased from the architecture narrative.

## Extension Rules

- New boundary payloads should land in `news_collector/contracts/`.
- New external integrations should stay in ingestion/infrastructure layers, not in `system/`.
- New editorial policy should live with editorial or policy modules, not in adapters or storage.
- New publication features should preserve the repo boundary: backend prepares artifacts and PRs; frontend owns render, routes, and deployment.

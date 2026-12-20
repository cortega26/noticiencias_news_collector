# Plan 267 — Editorial Publication Date as Canonical Date

Status: IN_PROGRESS
Created: 2026-12-16
Owner: Carlos Ortega / Pipeline Engineering
Risk class: Critical (Publication identity — LAW-B5)

## 1. Problem Statement

Noticiencias articles are not literal copies or verbatim translations of their base source: they are updated, primary-source-grounded, fact-checked, and enriched editorial pieces. Yet `PublicationIdentityResolver._derive_date()` currently sets `canonical_date` (which drives both `frontmatter.date` and the `YYYY-MM-DD-slug.md` filename/URL prefix) from the collected source's `published_date`.

Because articles are frequently drafted and published days or weeks after the original article or preprint, this causes four concrete defects:

1. **Buried homepage and archive ordering:** newly published articles appear behind older ones in `index.astro` (`getEditionDate`, `selectEditionPosts`), `/blog/`, and category pages, making the site look stale on the day of publication.
2. **Contradictory SEO & Discover signals:** `PostLayout.astro` emits `datePublished`, `article:published_time`, and visible `<time>` with the source's past date, contradicting the RSS `<pubDate>` workaround (`resolveFeedPubDate`).
3. **Premature staleness and skewed social ordering:** `check-content-staleness.js` ages articles from the source date, and `scripts/social/publish.js` orders candidates by `article.date`.
4. **Inconsistent source-date attribution:** some posts omit `sources[].date` on the base source while carrying the source date in `frontmatter.date`.

## 2. Goals & Acceptance Criteria

1. **Noticiencias' own publication date (UTC) is canonical for new articles (forward-only):**
   - When a publication run is enqueued or started (`PublicationRunWorkflow._enqueue` or `PublicationCheckpointRepository.standalone`), the UTC calendar date (`YYYY-MM-DD`) is materialized once at the workflow boundary and durably persisted in `WorkflowRun.run_metadata["publication_date"]`.
   - `PublicationCheckpointRepository.get_publication_date(run_id)` returns that persisted `date` (falling back deterministically to `row.started_at` in UTC for pre-Plan-267 rows, failing closed with `ValueError` on malformed persisted strings).
   - `RefineryEngine` passes the materialized `publication_date` into `PublicationIdentityResolver.resolve(..., publication_date=...)`.
   - In creation mode (Priority 3), `PublicationIdentityResolver` prefers the explicit `publication_date` (UTC date) over `published_date` / `collected_date`, still **never calling `datetime.now()`** inside the resolver (`LAW-B5`).
   - Invalid non-empty `publication_date` fails closed with `UndatedArticleError(article_id, "publication_date", ...)`.
2. **Existing articles and retries remain 100% immutable and idempotent:**
   - Priority 1 (DB `canonical_slug`) and Priority 2 (existing frontend file via manifest) continue to win unconditionally over Priority 3.
   - Already-published posts, URLs, and parked `waiting_for_image` checkpoints keep their locked `canonical_slug` and `frontmatter.date`.
   - Re-running the same `WorkflowRun` (or retrying a locked article) produces the exact same `canonical_date`, slug, and filename.
3. **Source publication date is preserved in `sources[].date`:**
   - `EditorialInput` extracts `source_published_date` (normalized ISO `YYYY-MM-DD` from `published_date`).
   - `ground_sources(..., source_date=...)` deterministically stamps `date = source_published_date` on the entry matching `source_url` whenever it is missing, removed as implausible, or mistakenly copied as Noticiencias' newer publication date (and on fallback `primary_added` entries), provided `source_date <= article_date`.
   - Operator-supplied `raw_text["sources"]` remains untouched.
4. **Temporal coherence in editorial generation:**
   - `EditorAgent.prepare_article` injects both `publication_date` (*Fecha de publicación en Noticiencias*) and `source_published_date` (*Fecha de publicación de la fuente original*) into `editor_context` and into `_cache_revision`.
   - `config/prompts.yaml` instructs the editor to anchor dates concretely when publication and source dates differ instead of inheriting relative words ("hoy", "ayer", "esta semana"), and clarifies that `sources[].date` is the cited source's date.
5. **Frontend analytics compatibility (`../noticiencias`):**
   - No schema change to `src/content.config.ts`, `src/schemas/post.ts`, or `news_collector/contracts/frontend_schema.py`.
   - `scripts/analytics/article-dataset.mjs` resolves `source_date` from `sources[].date` (preferring `source_url` match) with fallback to frontmatter `date` so `publication_lag_days` remains accurate for both legacy and Plan-267+ posts.
6. **Governance & documentation in sync:**
   - `docs/AGENTS.md` (LAW-B5) and `docs/PIPELINE_CONTRACTS.md` reflect the materialized UTC publication date order.

## 3. Migration & Compatibility Plan (LAW-B5)

- **Forward-only rollout:** No existing post in `../noticiencias/src/content/posts/` is renamed or re-dated; all indexed URLs remain immutable.
- **No database migration required:** `publication_date` is stored in the existing JSON column `workflow_runs.run_metadata["publication_date"]`; `WorkflowRun.started_at` provides a deterministic fallback for any pre-existing `waiting_for_image` row.
- **Backward compatibility for direct callers/tests:** Calling `PublicationIdentityResolver.resolve(id, article, posts_dir)` without `publication_date` preserves the existing `published_date` -> `collected_date` -> `UndatedArticleError` fallback.
- **Rollback safety:** Removing `publication_date` propagation cleanly reverts Priority 3 to legacy behavior without touching any locked DB `canonical_slug` or published post.

## 4. Implementation Details

### Backend (`noticiencias_news_collector`)
1. `news_collector/logic/workflows/publication_run_workflow.py`
   - Persist `"publication_date": now.date().isoformat()` in `_enqueue`.
2. `news_collector/storage/publication_checkpoint_repository.py`
   - Persist `"publication_date": now.date().isoformat()` in `standalone`.
   - Add `get_publication_date(run_id: int) -> date | None`.
3. `news_collector/logic/workflows/publication_identity.py`
   - Add keyword-only `publication_date: date | datetime | str | None = None` to `resolve()` and `_derive_date()`.
   - Normalize aware `datetime` to UTC date when resolving `publication_date`; fail closed with `UndatedArticleError` on malformed non-empty `publication_date`.
4. `news_collector/logic/workflows/refinery_engine.py` & `news_collector/logic/workflows/publication_pipeline.py`
   - Add optional `publication_date: date | datetime | str | None = None` on `RefineryEngine` (default `None`).
   - Resolve `publication_date` from `checkpoint_repository.get_publication_date(checkpoint_run_id)` in `run_publication_pipeline` and defensively in `RefineryEngine._resolve_identity`.
   - Pass `publication_date` into `self.identity_resolver.resolve(...)` and record it in `identity_resolved` stage details.
5. `news_collector/components/editorial/editorial_input.py`
   - Add `source_published_date: Optional[str] = None` parsed from `raw.get("published_date")` via pure ISO date normalization.
6. `news_collector/editorial/source_integrity.py` & `news_collector/components/editorial/editorial_publication_artifact.py`
   - Pass `source_published_date` through `PublicationArtifactInput` to `ground_sources(..., source_date=...)`.
   - Deterministically fill `date` on the `source_url` entry (and fallback `primary_added` entry) when valid (`<= article_date`) and missing, stripped, or erroneously stamped with Noticiencias' newer publication date.
7. `news_collector/components/editorial/ai_editor.py` & `config/prompts.yaml`
   - Thread `publication_date` and `source_published_date` into `editor_context`, `_format_editor_context_block`, `_cache_revision`, and `PublicationArtifactInput`.
   - Add temporal-coherence instruction to `editor.system` and source-date clarification to `enrichment.system`.
8. `docs/AGENTS.md` & `docs/PIPELINE_CONTRACTS.md`
   - Document materialized UTC publication date and updated identity resolution order.

### Frontend (`../noticiencias`)
1. `scripts/analytics/article-dataset.mjs` & `tests/article-dataset.test.ts`
   - Resolve `source_date` from `sources[].date` (matching `source_url` first) with fallback to frontmatter `date`.

## 5. Verification Plan

1. **Targeted new & existing unit/contract tests (backend):**
   - `PublicationIdentityResolver` creation-mode priority (`publication_date` wins over `published_date`/`collected_date`; Priority 1 DB slug and Priority 2 FS recovery override `publication_date`; aware non-UTC datetime converts to UTC date; malformed `publication_date` raises `UndatedArticleError` with `E_IDENTITY_NO_DATE`; omitting `publication_date` preserves legacy fallback).
   - `PublicationRunWorkflow._enqueue` & `PublicationCheckpointRepository.standalone` / `get_publication_date` (persisted UTC `publication_date`, legacy `started_at` fallback, malformed date fail-closed, cross-day resume keeps original date).
   - `RefineryEngine` end-to-end wiring (checkpointed + direct paths pass `publication_date` into `PublicationIdentityResolver` and `EditorAgent.prepare_article`, preserving `canonical_slug` across days).
   - `ground_sources` & `prepare_editorial_draft` (`sources[].date` filled from `source_published_date` when omitted, when LLM copied Noticiencias' date, or on fallback `primary_added`; future `source_date` ignored; `EditorialInput` date parsing; `editor_context` formatting & `_cache_revision` sensitivity).
2. **Backend governance gates (Critical change class):**
   - `make lint`
   - `make type`
   - `make test`
   - `make test-contracts`
   - `make test-boundaries`
   - `make test-timeshift`
   - `make quality-gate`
   - `make mutation` (checking `publication_identity.py` floor >= 77%)
   - `python scripts/validate_plans_ledger.py`
3. **Frontend governance gates (`../noticiencias`):**
   - `npm run lint`
   - `npm run typecheck`
   - `npm run validate:content`
   - `npm run test:audit`
   - `npm run check:contract-sync`

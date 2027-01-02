"""
Module role: Orchestrates the refinement pipeline to process articles using an editor agent, write them to a target repository, and manage Git operations.

Inputs:
- Dictionaries containing article data.
- Git repository objects and target directory paths.
- Configuration and database manager instances.

Outputs:
- Summary dictionaries of processed counts and errors.
- Boolean success indicators for single article processing.

Side effects:
- Writes Markdown files and JSON manifests to the local filesystem.
- Performs Git branching, committing, pushing, and creates pull requests on GitHub.
- Updates database states (e.g., canonical slugs, publication marks).
- Downloads images via HTTP.
- Appends to an enforcement log file.

Invariants:
- Re-processing reuses the original canonical identity to ensure URL immutability.
- Editorial policy is enforced before persistence, rejecting blocked articles.
- The pipeline handles images, optionally downloading them or using defaults on failure.

Failure modes:
- Returns False if policy validation fails or the auditor rejects content.
- Continues on individual article errors, recording them in the summary errors list.
- Fallback behaviors trigger on missing data (e.g., generating fallback slugs or using current dates).
"""

import concurrent.futures
import contextlib
import json
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, cast

from news_collector.components.editorial.ai_editor import EditorAgent
from news_collector.components.editorial.auditor import EditorialAuditor
from news_collector.components.editorial.editorial_input import EditorialInput
from news_collector.components.editorial.fact_check_correction import (
    UNPUBLISHABLE_ERROR_CODE,
)
from news_collector.components.publishing import GitHubPublisher
from news_collector.contracts import PublicationAttemptStageResult
from news_collector.contracts.admin import AdminRunProgress
from news_collector.contracts.editorial_draft import FINAL_REVIEW_POLICY, EditorialDraft
from news_collector.contracts.publication_checkpoint import (
    CheckpointIdentity,
    PublicationCheckpoint,
)
from news_collector.contracts.publication_validation import PublicationFailureClass
from news_collector.editorial.draft_identity import editorial_fingerprint
from news_collector.editorial.evidence_gate import (
    GATE_ERROR_CODE as EVIDENCE_GATE_ERROR_CODE,
)
from news_collector.editorial.evidence_gate import evaluate_evidence_gate
from news_collector.editorial.fact_check_policy import (
    FACT_CHECK_UNVERIFIED_ERROR_CODE,
    FactCheckGateDecision,
    evaluate_fact_check_attestation,
)
from news_collector.editorial.grounding import (
    build_source_text,
    check_grounding,
    format_pr_section,
    repair_text_hygiene,
)
from news_collector.editorial.health_claims import find_guarantee_language
from news_collector.editorial.multi_source import select_corroborating_sources
from news_collector.editorial.primary_sources import (
    screen_blocks,
    with_primary_evidence,
)
from news_collector.editorial.readability import analyze_body_readability
from news_collector.editorial.substance_gate import (
    ARTICLE_SUBSTANCE_ERROR_CODE,
    SOURCE_SUBSTANCE_ERROR_CODE,
    evaluate_article_substance,
    evaluate_source_substance,
)
from news_collector.editorial.voice_tics import check_voice_tics
from news_collector.logic.workflows._run_metadata import json_safe
from news_collector.logic.workflows.audit_scheduler import AuditRequest, AuditScheduler
from news_collector.logic.workflows.image_briefs import ImageBriefStore
from news_collector.logic.workflows.image_handler import (
    ArticleImageHandler,
    publication_safe_image_alt,
)
from news_collector.logic.workflows.pr_orchestrator import PROrchestrator
from news_collector.logic.workflows.primary_source_gate import primary_source_verdict
from news_collector.logic.workflows.publication_attempts import (
    PublicationAttempt,
    artifact_name,
    persist_interrupted_attempt,
    persist_publication_attempt,
)
from news_collector.logic.workflows.publication_identity import (
    PublicationIdentity,
    PublicationIdentityResolver,
)
from news_collector.logic.workflows.published_coverage import (
    candidate_dois,
    find_doi_coverage,
    load_registry,
    register_in_flight,
    stored_dois,
    sync_published_posts,
)
from news_collector.logic.workflows.target_repo_publication import (
    PublicationDeps,
    PublicationRequest,
    TargetRepoPublicationWorkflow,
)
from news_collector.logic.workflows.target_repo_writer import (
    PendingImageAsset,
    TargetRepoWriter,
)
from news_collector.storage.publication_checkpoint_repository import (
    PublicationCheckpointRepository,
)
from news_collector.utils.logger import get_logger
from news_collector.utils.text_cleaner import clean_html
from news_collector.utils.url_canonicalizer import article_public_url

if "TYPE_CHECKING":
    from news_collector.storage.database import DatabaseManager

logger = get_logger().create_module_logger("RefineryEngine")

PUBLICATION_PHASE_INDEX = {
    "prep": 0,
    "editor": 1,
    "audit": 2,
    "image": 3,
    "validate": 4,
    "pr": 5,
}

# Removing duplicate import if it exists further down

QUOTED_DATE_ONLY_FRONTMATTER_RE = re.compile(
    r'(?m)^[A-Za-z_][A-Za-z0-9_-]*:\s*(["\'])\d{4}-\d{2}-\d{2}\1\s*$'
)

_CONTRACT_REJECTED = object()

# Operator-facing run errors for image resolutions that queued a brief. The
# resolution's own `message` wins when present; these cover the branches that
# historically returned no message (logo/missing/download-failed), so the run
# error names the cause instead of a generic pipeline failure.
_IMAGE_BLOCKED_MESSAGES = {
    "missing_source_image": (
        "No usable source image for article {article_id} "
        "(missing_source_image): an original or licensed image is required. "
        "Add it in the Images desk and publish again."
    ),
    "third_party_image_blocked": (
        "The source image for article {article_id} is not reused without a "
        "licence (third_party_image_blocked): upload an original or licensed "
        "hero image in the Images desk and publish again."
    ),
    "image_download_failed": (
        "The source image for article {article_id} could not be downloaded "
        "(image_download_failed): upload an original or licensed hero image "
        "in the Images desk and publish again."
    ),
    "placeholder_image_debt": (
        "Article {article_id} still uses the placeholder image "
        "(placeholder_image_debt): upload a real hero image in the Images "
        "desk and publish again."
    ),
}

_IMAGE_BLOCKED_UNKNOWN_MESSAGE = (
    "Image resolution failed for article {article_id} ({reason}): add an "
    "original or licensed hero image in the Images desk and publish again."
)


from news_collector.logic.workflows.refinery_run_state import (  # noqa: F401
    _PublicationRun,
    _resolve_article_identity,
    _validation_error_fields,
)


class RefineryEngine:
    """
    Orchestrates the refinement pipeline:
    1. Processing articles via EditorAgent
    2. Managing File I/O for target repo
    3. Git operations (Branch, Commit, PR)
    4. Database updates
    """

    def __init__(
        self,
        db_manager: "DatabaseManager",
        git_handler: GitHubPublisher,
        editor_agent: EditorAgent,
        config: Any,
        contract_validator=None,
        remote_image_hosts: frozenset[str] | None = None,
        checkpoint_run_id: int | None = None,
        checkpoint_repository: PublicationCheckpointRepository | None = None,
        publication_date: date | datetime | str | None = None,
    ):
        self.db = db_manager
        # Plan 252: target dirs whose posts were synced into the registry.
        self._registry_synced: set[str] = set()
        self.config = config
        self.contract_validator = contract_validator
        self.checkpoint_run_id = checkpoint_run_id
        self.checkpoint_repository = checkpoint_repository
        self.publication_date: date | datetime | str | None = publication_date
        # Plan 228: network resolver for primary sources, injected by the
        # publication pipeline. None (tests, legacy callers) skips resolution.
        self.primary_source_resolver: Optional[Callable[[str], Dict[str, Any]]] = None
        self._prepared_draft: EditorialDraft | None = None
        self._last_waiting: dict | None = None
        from news_collector.editorial.policy import EditorialPolicy

        # Load Policy
        # Check app.editorial_mode first, fall back to root if needed (though we moved it)
        mode = getattr(self.config.app, "editorial_mode", "standard")
        self.policy = EditorialPolicy.from_mode(mode)

        # INTEGRITY CHECK
        integrity_mode = getattr(self.config.app, "policy_integrity_mode", "enforced")

        if integrity_mode == "disabled":
            logger.info("Policy Integrity Check DISABLED by configuration (Test Mode)")
        else:
            try:
                import news_collector.editorial

                manifest_path = (
                    Path(news_collector.editorial.__file__).parent
                    / "policy_manifest.json"
                )

                try:
                    self.policy.verify_integrity(manifest_path)
                except Exception as e:
                    if integrity_mode == "warn":
                        logger.warning(
                            f"Policy Integrity Check Failed (Mode: Warn): {e}"
                        )
                    else:
                        # Enforced (Default)
                        logger.critical(f"FATAL: Policy Integrity Check Failed: {e}")
                        raise e

            except Exception as e:
                # Catch-all for outer errors (import/path issues) unrelated to verification logic itself
                # unless it was the raised error from above
                if integrity_mode == "enforced":
                    logger.critical(f"FATAL: Policy Integrity System Error: {e}")
                    raise e
                logger.error(f"Policy Integrity System Error (Non-Fatal): {e}")

        logger.info(
            f"Refinery Engine initialized with Editorial Mode: {self.policy.mode.upper()}"
        )

        # Enforcement Log Path
        paths = getattr(config, "paths", None) or {}
        if isinstance(paths, dict):
            data_dir = paths.get("data_dir", "./data")
        else:
            data_dir = getattr(paths, "data_dir", "./data")
        # Plan 247: only a real str/Path is a data directory. ``os.PathLike``
        # also matches ``MagicMock`` (it implements ``__fspath__``), which
        # turned unconfigured test configs into ``MagicMock/...`` trees in the
        # repository root. Fail loudly instead of guessing a path.
        if not isinstance(data_dir, (str, Path)):
            raise TypeError(
                "RefineryEngine needs config.paths.data_dir as str or Path; "
                f"got {type(data_dir).__name__}"
            )
        self.data_dir = Path(data_dir)
        runtime_dir = self.data_dir / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        self.enforcement_log_path = (
            runtime_dir / "editorial_policy_enforcement_log.jsonl"
        )
        self.publication_attempts_dir = runtime_dir / "publication_attempts"
        self.publication_attempts_dir.mkdir(parents=True, exist_ok=True)
        self.image_briefs = ImageBriefStore(self.data_dir)

        self.editor = editor_agent
        self.git = git_handler

        # Auditor & Executor
        self.auditor = EditorialAuditor(self.config)

        # ThreadPool for Auditor (Non-blocking)
        from concurrent.futures import ThreadPoolExecutor

        self.executor = ThreadPoolExecutor(max_workers=1)
        self.audit_scheduler = AuditScheduler(self.db)

        self._last_blocked_error: Dict[str, str] | None = None

        # Mirror of the in-flight `publication_stages` list of the article
        # currently in `process_single_article` (plan 069): lets the
        # `process_articles` except-block persist accumulated stages when an
        # unexpected exception skips every explicit `persist_attempt` path.
        self._last_publication_stages: Optional[List[PublicationAttemptStageResult]] = (
            None
        )

        # Optional live-progress hook (admin GUI): called after every
        # `record_stage` with (article_id, stage_name, success). Advisory only —
        # a listener failure is logged and never alters the publication.
        self.stage_listener: Optional[Callable[[str, str, bool], None]] = None
        self.progress_listener: Optional[Callable[[AdminRunProgress], None]] = None

        self.writer = TargetRepoWriter()
        self.identity_resolver = PublicationIdentityResolver(
            db=self.db, manifest=self.writer
        )
        self.image_handler = ArticleImageHandler(
            image_briefs=self.image_briefs, remote_image_hosts=remote_image_hosts
        )
        self.pr_orchestrator = PROrchestrator(
            git=self.git, db=self.db, config=self.config
        )
        self.publication_workflow = TargetRepoPublicationWorkflow()

    def close(self) -> None:
        """Release the engine's only OS resource: the audit worker thread.

        The executor is `max_workers=1` and its thread starts lazily on the
        first audit submit, so this is safe (and idempotent) on an engine
        whose audit never ran. ``wait=False`` keeps the non-blocking audit
        contract: a task already running finishes and still persists its
        status through the done callback, while only tasks still queued are
        cancelled. Every owner of an engine is expected to call this —
        `run_publication_pipeline` does so in a ``finally``.
        """
        self.executor.shutdown(wait=False, cancel_futures=True)

    def process_articles(
        self, articles: List[Dict[str, Any]], target_repo_obj: Any, target_dir: Path
    ) -> Dict[str, Any]:
        """
        Processes a batch of articles.

        Args:
            articles: List of article dictionaries.
            target_repo_obj: git.Repo object for the target repository.
            target_dir: Path to the target repository root.

        Returns:
            Summary dictionary {processed_count, errors}
        """
        processed_count = 0
        errors = []
        waiting: list[dict[str, Any]] = []
        editorial_completed = 0

        for article in articles:
            article_id = "unknown"
            try:
                self._last_blocked_error = None
                self._last_waiting = None
                self._prepared_draft = None
                # Identifier
                article_id = _resolve_article_identity(article)
                logger.info(f"Refining item: {article_id}")

                if self.process_single_article(article, target_repo_obj, target_dir):
                    processed_count += 1
                    editorial_completed += 1
                elif self._last_waiting:
                    waiting.append(self._last_waiting)
                    editorial_completed += 1
                elif self._last_blocked_error:
                    errors.append({"id": article_id, **self._last_blocked_error})
                else:
                    # process_single_article returned False WITHOUT raising and
                    # WITHOUT a blocked-error code — e.g. a stage like
                    # frontend_publication_validation failed closed. The
                    # attempt summary was persisted with success=False; surface
                    # the failure to the caller instead of silently reporting
                    # "0 processed = success" (found 2026-08-11: a taxonomy
                    # contract violation aborted publication but the CLI/UI
                    # reported success).
                    errors.append({"id": article_id, **self._unattributed_failure()})

            except Exception as e:
                logger.error(f"Failed to process {article_id}: {e}")
                self._persist_interrupted_attempt(
                    article_id, self._last_publication_stages
                )
                entry = {
                    "id": article_id,
                    "error": str(e),
                    "message": getattr(e, "public_message", str(e)),
                }
                error_code = getattr(e, "error_code", None)
                if error_code:
                    entry["error_code"] = error_code
                errors.append(entry)

        return {
            "processed_count": processed_count,
            "errors": errors,
            "waiting": waiting,
            "waiting_for_image_count": len(waiting),
            "editorial_completed_count": editorial_completed,
        }

    @staticmethod
    def _record_grounding_stage(
        article: Dict[str, Any], refined_content: Any, record_stage: Any
    ) -> str:
        """Advisory grounding stage: NO failure here may abort a publication.
        Returns the PR-body section for the reviewer ("" when nothing to flag).

        Any error (checker defect, stage serialization) is logged with the article
        context and preserved as a structured skipped/error stage instead.
        """
        if not isinstance(refined_content, str):
            return ""
        article_id = article.get("id")
        try:
            report = check_grounding(refined_content, build_source_text(article))
            details = report.stage_details()
            success = not report.errors
            if report.errors or report.warnings:
                logger.warning(
                    f"Grounding [{article_id}]: {len(report.errors)} errors, "
                    f"{len(report.warnings)} warnings {report.by_kind()}"
                )
            record_stage("grounding", success, **details)
            return format_pr_section(report)
        except Exception as exc:  # noqa: BLE001 - advisory stage must never block
            logger.warning(
                f"Grounding check failed for {article_id} (advisory, ignored): {exc!r}"
            )
            try:
                record_stage(
                    "grounding", True, skipped_reason="checker_error", error=repr(exc)
                )
            except Exception as stage_exc:  # noqa: BLE001 - still advisory
                logger.warning(f"Could not record grounding error stage: {stage_exc!r}")
        return ""

    def _notify_stage(self, article_id: str, name: str, success: bool) -> None:
        listener = self.stage_listener
        if listener is None:
            return
        try:
            listener(article_id, name, success)
        except Exception as exc:  # progress is advisory; never break publishing
            logger.warning("Stage listener failed on {}: {}", name, exc)

    def _notify_progress(self, phase_key: str, step_key: str, step_status: str) -> None:
        listener = self.progress_listener
        if listener is None:
            return
        try:
            listener(
                AdminRunProgress(
                    phase_key=phase_key,
                    phase_index=PUBLICATION_PHASE_INDEX[phase_key],
                    phase_count=len(PUBLICATION_PHASE_INDEX),
                    step_key=step_key,
                    step_status=step_status,  # type: ignore[arg-type]
                )
            )
        except Exception as exc:  # progress is advisory; never break publishing
            logger.warning("Progress listener failed on {}: {}", step_key, exc)

    def _run_progress_step(
        self,
        phase_key: str,
        step_key: str,
        action: Callable[[], Any],
        *,
        succeeded: Callable[[Any], bool] | None = None,
    ) -> Any:
        self._notify_progress(phase_key, step_key, "running")
        try:
            result = action()
        except Exception:
            self._notify_progress(phase_key, step_key, "failed")
            raise
        ok = succeeded(result) if succeeded is not None else True
        self._notify_progress(phase_key, step_key, "completed" if ok else "failed")
        return result

    def _attach_primary_sources(
        self, article: Dict[str, Any], run: "_PublicationRun"
    ) -> Dict[str, Any]:
        """Plan 228: resolve the study/institution behind a news source.

        Runs once per article: a resumed snapshot already carries the result,
        so a page that changed later never invalidates a saved draft.
        """
        if self.primary_source_resolver is None or "primary_resolution" in article:
            return article
        from news_collector.editorial.primary_sources import is_first_party_source

        first_party = is_first_party_source(str(article.get("source_id") or ""))
        url = article_public_url(article) or ""
        try:
            outcome = self.primary_source_resolver(url)
        except Exception as exc:  # noqa: BLE001 - recorded, gates decide
            logger.error(f"Primary-source resolution crashed for {url}: {exc!r}")
            outcome = {"status": "fetch_failed", "links": [], "detail": repr(exc)}
        run.record_stage(
            "primary_sources",
            True,
            status=outcome.get("status"),
            first_party=first_party,
            links=[link.get("url") for link in outcome.get("links") or []],
            evidence_chars=sum(
                len(e.get("text") or "") for e in outcome.get("evidence") or []
            ),
        )
        # These keys must stay in adapters.PIPELINE_ENRICHMENT_KEYS: the contract
        # guard carries exactly that set through resume (see the parity test).
        return {
            **article,
            "primary_sources": list(outcome.get("links") or []),
            # Plan 230/261: primary & hydrated source text used as evidence.
            "primary_evidence": list(outcome.get("evidence") or []),
            "primary_resolution": outcome.get("status"),
            "source_first_party": first_party,
        }

    def _attach_corroborating_sources(
        self,
        article: Dict[str, Any],
        run: "_PublicationRun",
        *,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        """Plan 261: attach verified multi-source corroborating coverage from DB.

        Runs once on fresh publication attempts after primary-source resolution.
        Fail-open on minimal/mock DBs so unit tests and degraded DB paths keep
        working; never mutates keys outside ``primary_evidence``.
        """
        if not enabled:
            return article
        lookup = getattr(self.db, "get_corroborating_candidates", None)
        if not callable(lookup):
            return article
        raw_id = article.get("id")
        try:
            numeric_id = int(str(raw_id))
        except (TypeError, ValueError):
            return article
        try:
            candidates = lookup(numeric_id)
        except Exception as exc:  # noqa: BLE001 - corroboration is additive
            logger.warning(
                "Corroborating-source lookup failed for article {}: {!r}",
                numeric_id,
                exc,
            )
            return article
        if not isinstance(candidates, list) or not candidates:
            return article
        matched = select_corroborating_sources(article, candidates)
        if not matched:
            return article
        existing = list(article.get("primary_evidence") or [])
        seen_urls = {
            str(e.get("url") or "").rstrip("/") for e in existing if isinstance(e, dict)
        }
        added = [
            item
            for item in matched
            if str(item.get("url") or "").rstrip("/") not in seen_urls
        ]
        if not added:
            return article
        run.record_stage(
            "corroborating_sources",
            True,
            count=len(added),
            urls=[item["url"] for item in added],
            reasons=[item.get("match_reason", "") for item in added],
            chars=sum(len(item.get("text") or "") for item in added),
        )
        return {**article, "primary_evidence": [*existing, *added]}

    def process_single_article(
        self, article: Dict[str, Any], target_repo_obj: Any, target_dir: Path
    ) -> bool:
        """
        Orchestrates full cycle for one article.
        Returns True if successful (PR created), False otherwise.
        """
        # Reset first: a raise before any stage (e.g. identity resolve)
        # must not attribute the previous article's stages to this one.
        self._last_publication_stages = None
        article_id = _resolve_article_identity(article)
        run = _PublicationRun(self, article_id)

        # --- S1 GUARD: Enforce Content Contract via Injected Validator ---
        article = self._apply_contract_guard(article, run)
        if article is _CONTRACT_REJECTED:
            return False

        article = self._normalize_article_payload(article)
        resolved_now = "primary_resolution" not in article
        article = self._attach_primary_sources(article, run)
        article = self._attach_corroborating_sources(article, run, enabled=resolved_now)
        if resolved_now and self._hold_unsourced_before_editor(article, run):
            return False
        if resolved_now and self._hold_thin_source_before_editor(article, run):
            return False
        if self._hold_already_covered(article, target_dir, run):
            return False

        if (
            self.checkpoint_repository is not None
            and self.checkpoint_run_id is not None
        ):
            return self._process_checkpointed_article(
                article, article_id, target_repo_obj, target_dir, run
            )

        # --- B-01 / F-0012, F-0015: Publishing state recovery ---
        recovery = self._attempt_publishing_recovery(
            article_id, article, target_dir, run
        )
        if recovery is not None:
            return recovery

        # 1. Canonical Identity Check (Idempotency)
        posts_dir = target_dir / "src/content/posts"
        identity = self._run_progress_step(
            "prep",
            "identity_resolution",
            lambda: self._resolve_identity(article_id, article, posts_dir, run),
        )

        # 2. AI Processing
        # We pass canonical_date to ensure the frontmatter matches our filename expectation
        logger.info(f"Processing with intended date: {identity.canonical_date}")

        if not self._run_progress_step(
            "image",
            "image_resolution",
            lambda: self._resolve_article_image(
                article, article_id, identity, target_dir, run
            ),
            succeeded=bool,
        ):
            return False

        refinement = self._run_progress_step(
            "editor",
            "editor_refinement",
            lambda: self._refine_article(
                article, article_id, identity.canonical_date, run
            ),
            succeeded=lambda value: value is not None,
        )
        if refinement is None:
            return False
        refined_content, grounding_notes = refinement
        audit_should_run = self._audit_should_run(article, refined_content, article_id)

        # 3. Determine Output Filename (if not yet locked)
        identity = self._finalize_output_identity(
            article_id, refined_content, identity, posts_dir, run
        )

        if not self._run_progress_step(
            "audit",
            "editorial_publication_gates",
            lambda: self._enforce_publication_gates(
                article_id, refined_content, identity, run, article=article
            ),
            succeeded=bool,
        ):
            return False

        return self._publish_to_target_repo(
            target_repo_obj=target_repo_obj,
            target_dir=target_dir,
            article=article,
            refined_content=refined_content,
            grounding_notes=grounding_notes,
            audit_should_run=audit_should_run,
            run=run,
        )

    def _fact_check_chain_signature(self) -> list[dict[str, str]]:
        """Non-secret provider/model identities of the effective fact-check chain."""
        provider = getattr(self.editor, "fact_check_provider", None)
        members = getattr(provider, "providers", None)
        if isinstance(members, list) and members:
            return [
                {
                    "provider": str(
                        getattr(member, "name", "")
                        or member.__class__.__name__.replace("Provider", "").lower()
                    ),
                    "model": str(getattr(member, "model", "") or ""),
                }
                for member in members
            ]
        if provider is None:
            return []
        return [
            {
                "provider": str(
                    getattr(provider, "name", "")
                    or provider.__class__.__name__.replace("Provider", "").lower()
                ),
                "model": str(getattr(provider, "model", "") or ""),
            }
        ]

    def _draft_settings(self) -> dict:
        # Only explicit editorial inputs enter the fingerprint: never credentials.
        return {
            "policy": vars(self.policy),
            "final_review_policy": FINAL_REVIEW_POLICY,
            "limits": {
                name: getattr(self.editor, name, None)
                for name in ("min_content_length", "max_headline_retries")
            },
            "models": {
                name: str(getattr(self.editor, name, ""))
                for name in (
                    "model",
                    "editor_model",
                    "translator_model",
                    "headlines_model",
                    "enrichment_model",
                    "fact_check_model",
                )
            },
            "fact_check_chain": self._fact_check_chain_signature(),
            "prompts": getattr(self.editor, "prompts", {}),
        }

    def _refine_revision(
        self,
        article: dict,
        article_id: str,
        canonical_date: str,
        fingerprint: str,
        run: "_PublicationRun",
    ) -> tuple[str, str] | None:
        # Namespacing prevents legacy per-ID caches from restoring stale text.
        cache_dir = getattr(self.editor, "cache_dir", None)
        if isinstance(cache_dir, Path):
            self.editor.cache_dir = cache_dir / fingerprint
            self.editor.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            return self._refine_article(article, article_id, canonical_date, run)
        finally:
            if isinstance(cache_dir, Path):
                self.editor.cache_dir = cache_dir

    @staticmethod
    def _require(condition: bool, message: str) -> None:
        if not condition:
            raise RuntimeError(message)

    def _process_checkpointed_article(
        self,
        article: dict,
        article_id: str,
        target_repo_obj: Any,
        target_dir: Path,
        run: "_PublicationRun",
    ) -> bool:
        repository = self.checkpoint_repository
        run_id = self.checkpoint_run_id
        self._require(
            repository is not None and run_id is not None,
            "Checkpointed article processing requires both checkpoint_repository and checkpoint_run_id",
        )
        checkpoint = repository.load(run_id, article_id)
        if checkpoint is not None and checkpoint.status == "succeeded":
            return True
        if checkpoint is not None and checkpoint.status == "failed":
            self._last_blocked_error = {
                "error": "Previous item failed; explicit retry required"
            }
            return False
        recovery = self._attempt_publishing_recovery(
            article_id, article, target_dir, run
        )
        if recovery is not None:
            return recovery
        posts_dir = target_dir / "src/content/posts"
        fingerprint = editorial_fingerprint(article, self._draft_settings())
        identity = self._run_progress_step(
            "prep",
            "identity_resolution",
            lambda: self._resolve_identity(article_id, article, posts_dir, run),
        )
        if checkpoint is not None and checkpoint.fingerprint == fingerprint:
            draft = checkpoint.draft
            draft.assert_sealed()
            if identity.final_slug != checkpoint.identity.final_slug:
                raise ValueError(
                    "Persisted publication identity changed while waiting for image"
                )
            identity = PublicationIdentity(**checkpoint.identity.model_dump())
            identity.is_new = False
            self.editor.last_critic_verdict = draft.critic_verdict
            self._prepared_draft = draft
            refined_content, grounding_notes = (
                draft.preview_markdown,
                draft.grounding_notes,
            )
            run.record_stage("editor_refinement", True, reused_checkpoint=True)
        else:
            refinement = self._run_progress_step(
                "editor",
                "editor_refinement",
                lambda: self._refine_revision(
                    article, article_id, identity.canonical_date, fingerprint, run
                ),
                succeeded=lambda value: value is not None,
            )
            if refinement is None:
                return False
            refined_content, grounding_notes = refinement
            self._require(
                isinstance(self._prepared_draft, EditorialDraft),
                "Editorial refinement succeeded without producing a sealed EditorialDraft",
            )
            draft = self._prepared_draft
            identity = self._finalize_output_identity(
                article_id, refined_content, identity, posts_dir, run
            )
        if not self._run_progress_step(
            "audit",
            "editorial_publication_gates",
            lambda: self._enforce_publication_gates(
                article_id, refined_content, identity, run, article=article
            ),
            succeeded=bool,
        ):
            return False
        draft = EditorialDraft.model_validate(
            {**draft.model_dump(), "grounding_notes": grounding_notes, "seal": ""}
        )
        checkpoint = PublicationCheckpoint(
            article_id=article_id,
            article=json_safe(article),
            draft=draft,
            identity=CheckpointIdentity(**vars(identity)),
            fingerprint=fingerprint,
        )
        repository.save(run_id, checkpoint)
        if not self._run_progress_step(
            "image",
            "image_resolution",
            lambda: self._resolve_article_image(
                article, article_id, identity, target_dir, run
            ),
            succeeded=bool,
        ):
            self._require(
                self._last_waiting is not None,
                "Image resolution deferred publication without recording waiting metadata",
            )
            repository.save(
                run_id,
                checkpoint.model_copy(
                    update={
                        "status": "waiting_for_image",
                        **{
                            k: v
                            for k, v in self._last_waiting.items()
                            if k != "article_id"
                        },
                    }
                ),
            )
            return False
        image_url = article.get("image_url")
        if not isinstance(image_url, str) or not image_url:
            raise ValueError("Resolved publication image must have a nonempty URL")
        refined_content = self.editor.assemble_article(
            draft,
            image_url=image_url,
            image_alt=article.get("image_alt"),
            image_origin=article.get("image_origin"),
        )
        success = self._publish_to_target_repo(
            target_repo_obj=target_repo_obj,
            target_dir=target_dir,
            article=article,
            refined_content=refined_content,
            grounding_notes=draft.grounding_notes,
            audit_should_run=self._audit_should_run(
                article, refined_content, article_id
            ),
            run=run,
        )
        repository.save(
            run_id,
            checkpoint.model_copy(
                update={
                    "status": "succeeded" if success else "failed",
                    "pr_url": run.pr_url,
                }
            ),
        )
        return success

    def _audit_should_run(
        self, article: Dict[str, Any], refined_content: str, article_id: str
    ) -> bool:
        try:
            return bool(self.auditor.should_run_fast(article, refined_content))
        except Exception as e:
            logger.warning(f"Auditor pre-check failed for {article_id}: {e}")
            return False

    def _apply_contract_guard(self, article: Any, run: "_PublicationRun") -> Any:
        """S1 guard: enforce the content contract via the injected validator.

        Returns the validated article, or the `_CONTRACT_REJECTED` sentinel
        after recording + persisting the failed attempt.
        """
        if not self.contract_validator:
            return article
        try:
            return self.contract_validator(article)
        except Exception as e:
            # Requisito explícito: logger.warning(..., exc_info=True)
            # Y asegurar propagación en pruebas para caplog
            from news_collector.utils.logger import get_logger

            req_logger = get_logger().create_module_logger("RefineryEngine")
            req_logger.warning(
                "Data Contract Validation failure: Article {article_id} rejected: {e}",
                article_id=run.article_id,
                e=e,
                exc_info=True,
            )
            run.record_stage(
                "contract_validation",
                False,
                error=str(e),
            )
            run.persist_attempt(False)
            # Plan 239: name the failure. Runs 222-241 hid this behind the
            # generic "frontend validation or another stage" message for days.
            fields = _validation_error_fields(e)
            self._last_blocked_error = {
                "error": f"Contract validation rejected article {run.article_id}: {fields}",
                "message": (
                    "El artículo no cumple el contrato del colector "
                    f"(campos: {fields}). Es un fallo interno del pipeline, "
                    "no un rechazo editorial."
                ),
                "error_code": "contract_validation_failed",
            }
            return _CONTRACT_REJECTED

    def _unattributed_failure(self) -> Dict[str, str]:
        """Describe a False return that set no blocked error by its failed stage."""
        stages = self._last_publication_stages or []
        failed = next((stage for stage in reversed(stages) if not stage.success), None)
        if failed is None:
            return {
                "error": (
                    "Publication pipeline failed (see attempt summary "
                    "in data/runtime/publication_attempts/)"
                ),
                "message": (
                    "El pipeline de publicación falló antes de crear el PR sin "
                    "registrar la etapa. Revisa data/runtime/publication_attempts/."
                ),
                "error_code": "publication_stage_unknown",
            }
        raw_detail = failed.details.get("error") or failed.details.get("reason") or ""
        detail = str(raw_detail)[:300]
        suffix = f": {detail}" if detail else ""
        return {
            "error": f"Publication pipeline failed at stage '{failed.name}'{suffix}",
            "message": (
                f"La publicación falló en la etapa «{failed.name}»{suffix}. "
                "Detalle en data/runtime/publication_attempts/."
            ),
            "error_code": "publication_stage_failed",
            "failed_stage": failed.name,
        }

    def _attempt_publishing_recovery(
        self,
        article_id: str,
        article: Dict[str, Any],
        target_dir: Path,
        run: "_PublicationRun",
    ) -> bool | None:
        """Return the recovery outcome, or None to continue publishing."""

        with contextlib.suppress(ValueError, TypeError):
            run.numeric_id = int(article_id)

        if run.numeric_id is not None:
            recovery_result = self.pr_orchestrator.attempt_recovery(
                numeric_id=run.numeric_id,
                article_id=article_id,
                article=article,
                git_handler=self.git,
                target_dir=target_dir,
            )
            if recovery_result is not None:
                run.pr_url = recovery_result.pr_url
                if recovery_result.recovery_pending:
                    self._last_blocked_error = {
                        "error": "Publication recovery is pending",
                        "reason": "legacy_recovery_pending",
                    }
                    run.record_stage("publishing_recovery", False, pr_url=run.pr_url)
                    return False
                run.record_stage("publishing_recovery", True, pr_url=run.pr_url)
                run.persist_attempt(True)
                return True
            # recovery_result is None → no recovery needed, continue normal flow
        return None

    def _effective_publication_date(self) -> date | datetime | str | None:
        """Return the workflow-materialized UTC publication date, if any (plan 267)."""
        explicit = getattr(self, "publication_date", None)
        if explicit is not None and not (
            isinstance(explicit, str) and not explicit.strip()
        ):
            return explicit
        repository = getattr(self, "checkpoint_repository", None)
        run_id = getattr(self, "checkpoint_run_id", None)
        if repository is not None and run_id is not None:
            getter = getattr(repository, "get_publication_date", None)
            if callable(getter):
                return getter(run_id)
        return None

    def _resolve_identity(
        self,
        article_id: str,
        article: Dict[str, Any],
        posts_dir: Path,
        run: "_PublicationRun",
    ) -> PublicationIdentity:
        publication_date = self._effective_publication_date()
        if publication_date is not None:
            identity = self.identity_resolver.resolve(
                article_id, article, posts_dir, publication_date=publication_date
            )
        else:
            identity = self.identity_resolver.resolve(article_id, article, posts_dir)
        # For locked identities (P1/P2) output_filename and final_slug are already set.
        # For creation mode (P3) they remain as provisional values until after AI editing.
        run.final_slug = identity.final_slug if not identity.is_new else None
        run.output_filename = identity.output_filename if not identity.is_new else None
        recorded_pub_date = (
            publication_date.isoformat()
            if isinstance(publication_date, date)
            else (str(publication_date) if publication_date is not None else None)
        )
        run.record_stage(
            "identity_resolved",
            True,
            canonical_date=str(identity.canonical_date),
            publication_date=recorded_pub_date,
            is_new=identity.is_new,
            output_filename=run.output_filename,
        )
        return identity

    def _finalize_output_identity(
        self,
        article_id: str,
        refined_content: str,
        identity: PublicationIdentity,
        posts_dir: Path,
        run: "_PublicationRun",
    ) -> PublicationIdentity:
        """Lock the creation-mode slug from the AI-translated content and
        record the `slug_finalized` stage."""
        if identity.is_new:
            # Creation mode: derive slug from AI-translated content and apply collision check.
            # Pass self._extract_slug so that test-level monkeypatches are respected.
            identity = self.identity_resolver.finalize_slug(
                identity,
                refined_content,
                article_id,
                posts_dir,
                extract_slug_fn=self._extract_slug,
            )
        run.final_slug = identity.final_slug
        run.output_filename = identity.output_filename
        run.record_stage(
            "slug_finalized",
            bool(run.output_filename),
            final_slug=run.final_slug,
            output_filename=run.output_filename,
        )
        return identity

    @staticmethod
    def _image_blocked_message(reason: str | None, article_id: str) -> str:
        """Name the unresolved image cause in the run error (plan 168)."""
        template = _IMAGE_BLOCKED_MESSAGES.get(reason or "")
        if template is not None:
            return template.format(article_id=article_id)
        return _IMAGE_BLOCKED_UNKNOWN_MESSAGE.format(
            article_id=article_id, reason=reason or "unknown_reason"
        )

    def _resolve_article_image(
        self,
        article: Dict[str, Any],
        article_id: str,
        identity: PublicationIdentity,
        target_dir: Path,
        run: "_PublicationRun",
    ) -> bool:
        # preferred_slug is used for image-asset naming; only relevant when identity is stable.
        image_preferred_slug = identity.final_slug if not identity.is_new else None
        with tempfile.TemporaryDirectory(
            prefix="noticiencias-image-stage-"
        ) as staging_dir:
            img_resolution = self.image_handler.resolve(
                article=article,
                article_id=article_id,
                canonical_date=identity.canonical_date,
                preferred_slug=image_preferred_slug,
                target_dir=Path(staging_dir),
                download_fn=self._download_image,
            )
            pending_image_asset = None
            image_url = img_resolution.image_url or ""
            local_image_prefix = "~/assets/images/"
            if img_resolution.resolved and image_url.startswith(local_image_prefix):
                filename = image_url.removeprefix(local_image_prefix)
                if (
                    not filename
                    or Path(filename).name != filename
                    or "/" in filename
                    or "\\" in filename
                ):
                    raise ValueError("Resolved image has an unsafe local asset path")
                staged_image_path = (
                    Path(staging_dir) / "src" / "assets" / "images" / filename
                )
                if staged_image_path.is_file():
                    pending_image_asset = PendingImageAsset(
                        filename=filename,
                        content=staged_image_path.read_bytes(),
                    )
        if not img_resolution.resolved:
            if self.checkpoint_repository is not None:
                brief = self.image_briefs.find_for_article(article_id, [])
                self._last_waiting = {
                    "article_id": article_id,
                    "image_reason": img_resolution.reason,
                    "image_brief_slug": brief.slug if brief else None,
                }
                run.record_stage("image_wait", True, **self._last_waiting)
                logger.info(
                    "Editorial complete for {}; waiting for image ({})",
                    article_id,
                    img_resolution.reason,
                )
                return False
            run.record_stage("image_resolution", False)
            message = img_resolution.message or self._image_blocked_message(
                img_resolution.reason, article_id
            )
            self._last_blocked_error = {"error": message, "message": message}
            if img_resolution.reason:
                self._last_blocked_error["reason"] = img_resolution.reason
            logger.warning(f"Blocked before publish: {message}")
            run.persist_attempt(False)
            return False
        run.record_stage("image_resolution", True, image_url=img_resolution.image_url)
        run.pending_image_asset = pending_image_asset
        article["image_url"] = img_resolution.image_url
        if img_resolution.image_alt:
            article["image_alt"] = img_resolution.image_alt
        # Always overwrite: a reused article dict must never carry a stale
        # provenance from a previous attempt into this publication.
        article["image_origin"] = img_resolution.image_origin or "unknown"

        if article.get("image_url"):
            article["image_alt"] = publication_safe_image_alt(
                article.get("image_alt"), article.get("title", article_id)
            )
        return True

    def _record_editorial_rejection(
        self, article_id: str, error_code: str, reason: str
    ) -> None:
        """Plan 205: a final "do not publish" leaves the candidate pool.

        The decision is already final and recorded in the attempt; failing to
        persist the status must not hide it, but it is logged as an error
        because the article would otherwise be offered again.
        """
        try:
            numeric_id = int(article_id)
        except (TypeError, ValueError):
            logger.warning(
                "Editorial rejection not persisted: non-numeric article id {!r}.",
                article_id,
            )
            return
        try:
            self.db.reject_article_editorially(
                numeric_id, error_code=error_code, reason=reason
            )
        except Exception as exc:
            logger.error(
                "Could not persist editorial rejection for article {}: {}",
                article_id,
                exc,
            )

    def _refine_article(
        self,
        article: Dict[str, Any],
        article_id: str,
        canonical_date: str,
        run: "_PublicationRun",
    ) -> tuple[str, str] | None:
        """Run the editor plus the advisory snapshots.

        Returns `(refined_content, grounding_notes)`, or None when editorial
        policy blocks the article (the blocked attempt is persisted).
        """
        # Apply Policy to Editor
        self.editor.critic_threshold = self.policy.critic_threshold
        logger.info(
            f"Enforcing Critic Threshold: {self.policy.critic_threshold} (Mode: {self.policy.mode})"
        )

        progress_listener = getattr(self, "progress_listener", None)
        previous_progress_callback = getattr(self.editor, "progress_callback", None)
        if progress_listener is not None:
            self.editor.progress_callback = lambda step_key: self._notify_progress(
                "editor", step_key, "running"
            )
        try:
            if getattr(self, "checkpoint_repository", None) is not None:
                self._prepared_draft = self.editor.prepare_article(
                    article,
                    override_date=canonical_date,
                    explicit_article_id=article_id,
                )
                refined_content = self._prepared_draft.preview_markdown
            else:
                refined_content = self.editor.process_article(
                    article,
                    override_date=canonical_date,
                    explicit_article_id=article_id,
                )
        except ValueError as ve:
            error_code = getattr(ve, "error_code", None)
            if error_code:
                self._last_blocked_error = {
                    "error": str(ve),
                    "message": str(ve),
                    "error_code": error_code,
                }
                correction_record = getattr(ve, "correction_record", None)
                stage_details: dict[str, Any] = {
                    "error_code": error_code,
                    "error": str(ve),
                }
                if isinstance(correction_record, dict):
                    stage_details["correction_record"] = correction_record
                logger.warning(f"Blocked before publish ({error_code}): {ve}")
                run.record_stage("editor_refinement", False, **stage_details)
                run.persist_attempt(False)
                if error_code == UNPUBLISHABLE_ERROR_CODE:
                    self._record_editorial_rejection(article_id, error_code, str(ve))
                return None
            if "Translation Guardrail" in str(ve):
                logger.warning(f"Blocked by Editorial Policy (Critic): {ve}")
                run.record_stage("editor_refinement", False, error=str(ve))
                run.persist_attempt(False)
                return None
            raise ve
        finally:
            if progress_listener is not None:
                self.editor.progress_callback = previous_progress_callback

        # A source-aware critic may prove close paragraph-level replication even
        # after its bounded repair cycle. Unlike stylistic scores, that specific
        # outcome must not reach a publication PR without editorial revision.
        # Missing source, cached legacy verdicts and infra errors do not block.
        verdict = getattr(self.editor, "last_critic_verdict", None)
        if (
            isinstance(verdict, dict)
            and verdict.get("approved") is False
            and verdict.get("value_add_assessment") == "close_paraphrase"
        ):
            message = (
                "Editorial review required: close paraphrase without "
                "identifiable added value."
            )
            self._last_blocked_error = {
                "error": message,
                "message": message,
                "error_code": "E_EDITORIAL_VALUE_ADD",
            }
            run.record_stage(
                "editor_refinement",
                False,
                error_code="E_EDITORIAL_VALUE_ADD",
                error=message,
                value_add_evidence=verdict.get("value_add_evidence"),
            )
            run.persist_attempt(False)
            logger.warning(message)
            return None

        run.record_stage("editor_refinement", True)
        return self._record_advisory_stages(article, refined_content, run)

    def _record_advisory_stages(
        self,
        article: Dict[str, Any],
        refined_content: str,
        run: "_PublicationRun",
    ) -> tuple[str, str]:
        """Hygiene repair, critic verdict, grounding and readability.

        All advisory: none of these may block publication. Returns the
        repaired content and the grounding notes for the PR body.
        """
        # Deterministic typography repair over the whole file (frontmatter and
        # body): the model habitually emits U+202F before units and U+2011 in
        # compounds. Pure string replacement; recorded only when it changed
        # something so clean runs stay quiet.
        # Sealed work cannot be edited between the final review and publication.
        sealed = isinstance(
            getattr(self, "_prepared_draft", None), EditorialDraft
        ) or isinstance(getattr(self.editor, "last_fact_check_attestation", None), dict)
        if isinstance(refined_content, str) and not sealed:
            refined_content, repaired_chars = repair_text_hygiene(refined_content)
            if repaired_chars:
                logger.info(f"Text hygiene: repaired {repaired_chars} special chars.")
                run.record_stage("text_hygiene", True, repaired_chars=repaired_chars)

        # Editorial-critic verdict snapshot (plan 076): the editor stashes
        # its last verdict on `last_critic_verdict`; mock editors lack the
        # attribute and are skipped via getattr. Stage success mirrors the
        # verdict — a published-with-caveat article shows a red critic row.
        critic_verdict = getattr(self.editor, "last_critic_verdict", None)
        if isinstance(critic_verdict, dict) and isinstance(
            critic_verdict.get("average"), (int, float)
        ):
            run.record_stage(
                "editorial_critic",
                bool(critic_verdict.get("approved", False)),
                average=float(critic_verdict["average"]),
            )

        # Plan 265: record structured fact_check and quote_fidelity stages so
        # publication_attempts/*.json and Admin /quality surface verification health.
        self._record_fact_check_and_quote_stages(run)

        # Editorial grounding (advisory, never blocks): compares figures, vague
        # quantities and scope claims of the refined file with the source text the
        # editor wrote from. Findings persist in the attempt summary for review.
        grounding_notes = self._record_grounding_stage(
            article, refined_content, run.record_stage
        )

        # Deterministic audience-readability snapshot (plan 065): pure
        # computation over the refined body, advisory only — it never blocks.
        # The stage persists in the attempt summary (visible via the publish
        # status API) so editors can track legibility per article.
        try:
            readability = analyze_body_readability(refined_content)
        except Exception as err:
            logger.warning(
                "Readability analysis failed (fail-open, continuing): {}",
                err,
            )
            run.record_stage("readability", True, skipped_reason="checker_error")
        else:
            logger.info(
                f"Readability: IFSZ={readability.ifsz} ({readability.grade}), "
                f"suitability={readability.suitability} over "
                f"{readability.words} words / {readability.sentences} sentences."
            )
            run.record_stage("readability", True, **readability.stage_details())

        # Deterministic voice-tic lint + health guarantee-language check
        # (spec-editorial-quality-lifts L3/L4): pure computation over the
        # refined body, advisory only — never blocks. Persisted per article
        # so editors can track prose hygiene next to legibility.
        if isinstance(refined_content, str):
            self._record_prose_hygiene_stages(article, refined_content, run)

        draft = getattr(self, "_prepared_draft", None)
        packet = (
            draft.grounding_notes
            if isinstance(draft, EditorialDraft)
            else getattr(self.editor, "last_review_notes", "")
        )
        if isinstance(packet, str) and packet:
            grounding_notes = packet + "\n\n" + grounding_notes
        return refined_content, grounding_notes

    def _record_fact_check_and_quote_stages(self, run: "_PublicationRun") -> None:
        """Record structured fact_check and quote_fidelity stage snapshots (Plan 265)."""
        draft = getattr(self, "_prepared_draft", None)
        att = (
            draft.fact_check_attestation
            if isinstance(draft, EditorialDraft) and draft.fact_check_attestation
            else getattr(self.editor, "last_fact_check_attestation", None)
        )
        verdict = getattr(self.editor, "last_source_support_verdict", None)
        if isinstance(att, dict):
            corrections = (
                verdict.get("corrections") if isinstance(verdict, dict) else None
            )
            attempts = (
                len(corrections.get("attempts") or [])
                if isinstance(corrections, dict)
                else 0
            )
            disputed_raw = att.get("disputed_count")
            disputed_count = (
                disputed_raw
                if isinstance(disputed_raw, int) and not isinstance(disputed_raw, bool)
                else 0
            )
            run.record_stage(
                "fact_check",
                att.get("status") in ("reviewed", "manual_override")
                and disputed_count == 0,
                status=att.get("status"),
                claims_total=att.get("claims_total"),
                claims_checked=att.get("claims_checked"),
                confirmed=att.get("confirmed_count"),
                uncertain=att.get("uncertain_count"),
                disputed=att.get("disputed_count"),
                body_audit_status=att.get("body_audit_status"),
                body_findings=att.get("body_findings_count"),
                corrected=attempts > 0,
                correction_attempts=attempts,
                provider=att.get("provider"),
                model=att.get("model"),
                independent=att.get("independent_from_drafter"),
            )
        elif isinstance(verdict, dict) and verdict.get("verification_status"):
            run.record_stage(
                "fact_check",
                verdict.get("verification_status") == "reviewed",
                status=verdict.get("verification_status"),
                claims_checked=verdict.get("claims_checked"),
            )
        quote_check = getattr(self.editor, "last_quote_check", None)
        if isinstance(quote_check, dict) and quote_check.get("checked"):
            run.record_stage(
                "quote_fidelity",
                not quote_check.get("remaining"),
                checked=quote_check.get("checked"),
                repaired=bool(quote_check.get("repaired")),
                removed_count=len(quote_check.get("removed") or ()),
            )

    @staticmethod
    def _record_prose_hygiene_stages(
        article: Dict[str, Any], refined_content: str, run: "_PublicationRun"
    ) -> None:
        """Record voice-tic + health-guarantee advisory stages (L3/L4).

        Extracted from `_record_advisory_stages` so each gate stays small;
        same fail-open contract (never blocks, never raises — callers treat
        checker defects as invisible, mirroring the grounding stage).
        """
        article_id = article.get("id")
        try:
            tics = check_voice_tics(refined_content)
        except Exception as err:
            logger.warning(
                "Voice-tic lint failed for [{}] (fail-open, continuing): {}",
                article_id,
                err,
            )
            run.record_stage("voice_tics", True, skipped_reason="checker_error")
        else:
            if tics:
                logger.warning(
                    f"Voice tics [{article_id}]: "
                    + "; ".join(f"{t.code}x{t.count}" for t in tics)
                )
            run.record_stage(
                "voice_tics",
                True,
                findings=len(tics),
                codes=[t.code for t in tics],
            )
        try:
            guarantees = find_guarantee_language(
                refined_content,
                category=article.get("category"),
                metadata_category=article.get("metadata_category"),
            )
        except Exception as err:
            logger.warning(
                "Health-guarantee check failed for [{}] (fail-open, continuing): {}",
                article_id,
                err,
            )
            run.record_stage("health_guarantees", True, skipped_reason="checker_error")
        else:
            if guarantees:
                logger.warning(
                    f"Health guarantees [{article_id}]: "
                    + "; ".join(f"{g.code}x{g.count}" for g in guarantees)
                )
            run.record_stage(
                "health_guarantees",
                True,
                findings=len(guarantees),
                codes=[g.code for g in guarantees],
            )

    def _enforce_publication_gates(
        self,
        article_id: str,
        refined_content: str,
        identity: PublicationIdentity,
        run: "_PublicationRun",
        *,
        article: Dict[str, Any],
    ) -> bool:
        # --- POLICY ENFORCEMENT: AUDITOR CHECK ---
        # OBJECTIVE: Enforce Policy BEFORE Persistence (Writing File / Manifest / Git)
        # Check cached score first.
        cached_score = self.auditor.get_cached_score(article_id)

        if not self._enforce_editorial_policy(article_id, cached_score):
            logger.warning(
                f"Article {article_id} rejected by Editorial Policy (Auditor/Strictness)."
            )
            run.record_stage("policy_gate", False)
            run.persist_attempt(False)
            return False
        run.record_stage("policy_gate", True)

        if self._has_quoted_date_only_frontmatter(refined_content):
            logger.error(
                "Quoted date-only frontmatter detected for article {}. Aborting before branch/commit/push.",
                article_id,
            )
            run.record_stage("frontmatter_guard", False, reason="quoted_date_only")
            run.persist_attempt(False)
            return False
        run.record_stage("frontmatter_guard", True)

        # Plan 265 / 209: enforce sealed fact-check attestation on BOTH fresh and
        # resumed checkpointed drafts before image work, branch, commit or PR.
        if not self._enforce_fact_check_attestation_gate(article_id, run, article):
            return False
        # Plan 212: every path to the frontend (fresh draft or resumed
        # checkpoint) passes here, before any branch, commit or PR exists.
        if not self._enforce_evidence_gate(article, refined_content, run):
            return False
        # Plan 260: block under-developed or truncated drafts before image work.
        if not self._enforce_article_substance(article, refined_content, run):
            return False
        # Primary-source hold, before the image step: a held post must not
        # spend an image generation (the target-repo check stays as backstop).
        if not self._enforce_primary_source(article, refined_content, run):
            return False

        # Persist canonical slug AFTER policy approval (B-02 / F-0018)
        # Only needed for new articles; P1/P2 identities already have DB entries.
        if identity.is_new and run.final_slug:
            self.identity_resolver.register_slug(article_id, run.final_slug)
        return True

    def _enforce_primary_source(
        self, article: Dict[str, Any], refined_content: Any, run: "_PublicationRun"
    ) -> bool:
        """Hold a draft whose sources include no primary source.

        Same verdict as the target-repo gate, applied before the image step.
        The article leaves the candidate pool (Plan 205 rejection writer) so
        the daily job does not pick it again; release is manual.
        """
        if not isinstance(refined_content, str):
            return True
        verdict = primary_source_verdict(refined_content)
        run.record_stage("primary_source", verdict.ok, reason=verdict.reason)
        if verdict.ok:
            return True
        self._hold_missing_primary_source(article, verdict.reason, run)
        return False

    def _hold_unsourced_before_editor(
        self, article: Dict[str, Any], run: "_PublicationRun"
    ) -> bool:
        """Plan 241: hold before any LLM call when the source links nothing primary.

        Only a page that was read and linked no primary source, from a source
        that is not first-party, is held: the editor could then pass the final
        gate only by citing a study the resolver did not find on that page.
        Resumed snapshots never reach here, so a sealed draft is not re-judged.
        """
        screen = {
            "status": article.get("primary_resolution"),
            "first_party": article.get("source_first_party"),
        }
        if not screen_blocks(screen):
            return False
        reason = "la página de origen no enlaza un estudio, DOI ni institución"
        run.record_stage("primary_source", False, reason=reason, early=True)
        self._hold_missing_primary_source(article, reason, run)
        return True

    def _hold_thin_source_before_editor(
        self, article: Dict[str, Any], run: "_PublicationRun"
    ) -> bool:
        """Plan 260: block thin summary_only/fallback sources before LLM spend."""
        decision = evaluate_source_substance(article)
        if decision.ok:
            return False
        article_id = str(article.get("id") or "")
        message = f"Evidencia fuente insuficiente: {decision.reason}"
        logger.warning(
            f"Blocked before publish ({SOURCE_SUBSTANCE_ERROR_CODE}): {message}"
        )
        run.record_stage(
            "source_substance", False, early=True, **decision.stage_details()
        )
        self._last_blocked_error = {
            "error": message,
            "message": message,
            "error_code": SOURCE_SUBSTANCE_ERROR_CODE,
        }
        self._record_editorial_rejection(
            article_id, SOURCE_SUBSTANCE_ERROR_CODE, message
        )
        run.persist_attempt(False)
        return True

    def _enforce_article_substance(
        self, article: Dict[str, Any], refined_content: Any, run: "_PublicationRun"
    ) -> bool:
        """Plan 260: block short, unstructured, or truncated drafts fail-closed."""
        if not isinstance(refined_content, str):
            return True
        article_id = str(article.get("id") or "")
        try:
            decision = evaluate_article_substance(refined_content)
        except Exception as exc:  # noqa: BLE001 - a gate must fail closed
            logger.error(
                f"Substance gate failed for {article_id}; blocking (fail closed): {exc!r}"
            )
            message = f"Substance gate could not run: {exc!r}"
            self._last_blocked_error = {
                "error": message,
                "message": message,
                "error_code": ARTICLE_SUBSTANCE_ERROR_CODE,
            }
            run.record_stage(
                "article_substance",
                False,
                error_code=ARTICLE_SUBSTANCE_ERROR_CODE,
                reason="checker_error",
                error=repr(exc),
            )
            run.persist_attempt(False)
            return False
        run.record_stage("article_substance", decision.ok, **decision.stage_details())
        if decision.ok:
            return True
        message = decision.message()
        logger.warning(
            f"Blocked before publish ({ARTICLE_SUBSTANCE_ERROR_CODE}): {message}"
        )
        self._last_blocked_error = {
            "error": message,
            "message": message,
            "error_code": ARTICLE_SUBSTANCE_ERROR_CODE,
        }
        run.persist_attempt(False)
        return False

    def _hold_already_covered(
        self, article: Dict[str, Any], target_dir: Path, run: "_PublicationRun"
    ) -> bool:
        """Plan 252: never tell again a study that is already published.

        Runs before any LLM call, on resumed snapshots too: a study published
        while this article waited is just as covered. Reads the registry,
        synced once per batch from the target checkout (reset to ``main``).
        The candidate's own post never blocks it.
        """
        self._sync_published_registry(target_dir)
        dois = candidate_dois(article) | stored_dois(self.db, article.get("id"))
        if not dois:
            return False
        coverage = find_doi_coverage(
            dois, load_registry(self.db), own_id=article.get("id")
        )
        if coverage is None:
            return False
        message = (
            f"Ya publicado: el estudio {coverage.doi} ya está en {coverage.covered_by}"
        )
        logger.warning(f"Blocked before publish (already_covered): {message}")
        run.record_stage(
            "already_covered",
            False,
            doi=coverage.doi,
            covered_by=coverage.covered_by,
            early=True,
        )
        self._last_blocked_error = {
            "error": message,
            "message": message,
            "error_code": "already_covered",
        }
        self._record_editorial_rejection(
            str(article.get("id") or ""), "already_covered", message
        )
        run.persist_attempt(False)
        return True

    def _sync_published_registry(self, target_dir: Path) -> None:
        """Plan 252: sync the registry from the checkout once per target dir."""
        key = str(Path(target_dir).resolve())
        # setdefault: engines built without __init__ (test doubles) still work.
        synced: set[str] = self.__dict__.setdefault("_registry_synced", set())
        if key in synced:
            return
        posts_dir = Path(target_dir) / "src/content/posts"
        try:
            count = sync_published_posts(self.db, posts_dir)
        except ValueError as exc:
            # Wrong or empty checkout: keep the last good registry, loudly.
            logger.error(f"{exc}; el gate usa el registro anterior")
        else:
            logger.info(
                f"Plan 252: registro de publicados sincronizado ({count} posts)"
            )
        synced.add(key)

    def _register_in_flight(
        self, target_dir: Path, output_filename: str | None
    ) -> None:
        """Plan 252: the post an open PR proposes covers its study meanwhile.

        The PR already exists, so a failure here does not undo it; it is
        logged as an error because a second outlet's version could slip in.
        """
        if not output_filename:
            return
        post_path = Path(target_dir) / "src/content/posts" / output_filename
        try:
            register_in_flight(self.db, post_path)
        except Exception as exc:  # noqa: BLE001 - logged loudly; the PR stands
            logger.error(
                f"Plan 252: no se registró el PR en curso {post_path}: {exc!r}"
            )

    def _hold_missing_primary_source(
        self, article: Dict[str, Any], reason: str, run: "_PublicationRun"
    ) -> None:
        article_id = str(article.get("id") or "")
        message = f"Sin fuente primaria: {reason}"
        logger.warning(f"Blocked before publish (missing_primary_source): {message}")
        self._last_blocked_error = {
            "error": message,
            "message": message,
            "error_code": "missing_primary_source",
        }
        self._record_editorial_rejection(article_id, "missing_primary_source", message)
        run.persist_attempt(False)

    def _enforce_fact_check_attestation_gate(
        self, article_id: str, run: "_PublicationRun", article: dict
    ) -> bool:
        """Fail-closed check of the sealed draft's Stage 7 attestation (Plan 265 / 209)."""
        draft = getattr(self, "_prepared_draft", None)
        if not isinstance(draft, EditorialDraft):
            return True
        raw_fc = draft.frontmatter.get("fact_check")
        decision = evaluate_fact_check_attestation(
            draft.fact_check_attestation,
            final_claims=raw_fc if isinstance(raw_fc, list) else None,
            body_text=draft.content,
        )
        if decision.ok:
            source = EditorialInput.from_raw(article, article_id)
            evidence = with_primary_evidence(
                clean_html(source.content), article.get("primary_evidence")
            )
            if draft.article_id == article_id and draft.matches_final_review(evidence):
                return True
            decision = FactCheckGateDecision(
                ok=False,
                error_code=FACT_CHECK_UNVERIFIED_ERROR_CODE,
                reason="El borrador, la evidencia o la política difieren de la revisión final.",
            )
        logger.warning(
            f"Blocked before publish ({decision.error_code}) for {article_id}: "
            f"{decision.reason}"
        )
        self._last_blocked_error = {
            "error": decision.reason,
            "message": decision.reason,
            "error_code": decision.error_code,
        }
        run.record_stage(
            "fact_check",
            False,
            error_code=decision.error_code,
            reason=decision.reason,
            issues=list(decision.issues),
        )
        run.persist_attempt(False)
        return False

    def _enforce_evidence_gate(
        self, article: Dict[str, Any], refined_content: Any, run: "_PublicationRun"
    ) -> bool:
        """Block drafts whose specifics the ingested evidence does not contain.

        Unlike the advisory grounding stage this is a gate: a defect in the
        checker itself blocks (fail closed) instead of letting the draft through.
        Non-string content (mock editors) has nothing to check.
        """
        if not isinstance(refined_content, str):
            return True
        article_id = article.get("id")
        try:
            decision = evaluate_evidence_gate(
                refined_content, build_source_text(article)
            )
        except Exception as exc:  # noqa: BLE001 - a gate must fail closed
            logger.error(
                f"Evidence gate failed for {article_id}; blocking (fail closed): {exc!r}"
            )
            message = f"Evidence gate could not run: {exc!r}"
            self._last_blocked_error = {
                "error": message,
                "message": message,
                "error_code": EVIDENCE_GATE_ERROR_CODE,
            }
            run.record_stage(
                "evidence_gate",
                False,
                error_code=EVIDENCE_GATE_ERROR_CODE,
                reason="checker_error",
                error=repr(exc),
            )
            run.persist_attempt(False)
            return False
        run.record_stage(
            "evidence_gate", not decision.blocked, **decision.stage_details()
        )
        if not decision.blocked:
            return True
        message = decision.message()
        logger.warning(
            f"Blocked before publish ({EVIDENCE_GATE_ERROR_CODE}): {message}"
        )
        self._last_blocked_error = {
            "error": message,
            "message": message,
            "error_code": EVIDENCE_GATE_ERROR_CODE,
        }
        run.persist_attempt(False)
        return False

    def _publish_to_target_repo(
        self,
        *,
        target_repo_obj: Any,
        target_dir: Path,
        article: Dict[str, Any],
        refined_content: str,
        grounding_notes: str,
        audit_should_run: bool,
        run: "_PublicationRun",
    ) -> bool:
        """Delegate the target-repo stages to TargetRepoPublicationWorkflow
        (plan 060 Phase 7b), then keep the engine-owned side effects — audit
        scheduling and attempt persistence — in the historical order."""
        progress_kwargs = (
            {
                "progress_listener": lambda phase_key, step_key, step_status: self._notify_progress(
                    phase_key, step_key, step_status
                )
            }
            if self.progress_listener is not None
            else {}
        )
        outcome = self.publication_workflow.publish(
            PublicationRequest(
                article=article,
                article_id=run.article_id,
                numeric_id=run.numeric_id,
                output_filename=run.output_filename,
                refined_content=refined_content,
                grounding_notes=grounding_notes,
                target_repo_obj=target_repo_obj,
                target_dir=target_dir,
                attempts_dir=self.publication_attempts_dir,
                pending_image_asset=run.pending_image_asset,
            ),
            PublicationDeps(
                writer=self.writer,
                git=self.git,
                pr_orchestrator=self.pr_orchestrator,
                db=self.db,
            ),
            record_stage=run.record_stage,
            **progress_kwargs,
        )
        run.branch_name = outcome.branch_name
        run.pr_url = outcome.pr_url
        run.validation_summary_path = outcome.validation_summary_path
        if outcome.pr_url:
            self._register_in_flight(target_dir, run.output_filename)
        if not outcome.success:
            run.persist_attempt(False, failure_class=outcome.failure_class)
            return False
        self._schedule_or_skip_audit(article, refined_content, audit_should_run, run)
        run.persist_attempt(True)
        return True

    def _schedule_or_skip_audit(
        self,
        article: Dict[str, Any],
        refined_content: str,
        audit_should_run: bool,
        run: "_PublicationRun",
    ) -> None:
        source_url = article_public_url(article) or ""
        if audit_should_run:
            self._record_audit_status(
                article_numeric_id=run.numeric_id,
                status="audit_pending",
                reason="Auditor task submitted after PR creation.",
                attempts=0,
            )
            self._schedule_optional_audit(
                article_id=run.article_id,
                article_numeric_id=run.numeric_id,
                content=refined_content,
                source_url=source_url,
                article_data=article,
            )
        else:
            self._record_audit_status(
                article_numeric_id=run.numeric_id,
                status="audit_skipped",
                reason="Auditor trigger conditions not met.",
                attempts=0,
            )

    def _persist_publication_attempt_summary(
        self,
        *,
        article_id: str,
        success: bool,
        stages: list[PublicationAttemptStageResult],
        target_repo: str | None = None,
        output_filename: str | None = None,
        final_slug: str | None = None,
        branch_name: str | None = None,
        pr_url: str | None = None,
        validation_summary_path: str | None = None,
        failure_class: PublicationFailureClass | None = None,
    ) -> None:
        """Compatibility delegate (plan 060 Phase 7a): PublicationAttempts owns
        the artifact format. Reads `self.publication_attempts_dir` at call time
        so per-instance redirection (tests, config) keeps working."""
        persist_publication_attempt(
            self.publication_attempts_dir,
            PublicationAttempt(
                article_id=article_id,
                success=success,
                stages=stages,
                target_repo=target_repo,
                output_filename=output_filename,
                final_slug=final_slug,
                branch_name=branch_name,
                pr_url=pr_url,
                validation_summary_path=validation_summary_path,
                failure_class=failure_class,
            ),
        )

    @staticmethod
    def _safe_publication_artifact_name(article_id: str) -> str:
        """Compatibility delegate (plan 060 Phase 7a): kept so existing test
        and harness call sites keep resolving `RefineryEngine.<name>`."""
        return artifact_name(article_id)

    def _persist_interrupted_attempt(
        self,
        article_id: str,
        stages: Optional[List[PublicationAttemptStageResult]],
    ) -> None:
        """Compatibility delegate (plan 060 Phase 7a)."""
        persist_interrupted_attempt(self.publication_attempts_dir, article_id, stages)

    @property
    def _last_audit_future(self) -> Optional[concurrent.futures.Future]:
        """Compatibility shim (plan 060 Phase 7a): backpressure state lives on
        AuditScheduler; existing callers/tests still read/write it here."""
        return self.audit_scheduler.last_future

    @_last_audit_future.setter
    def _last_audit_future(self, value: Optional[concurrent.futures.Future]) -> None:
        self.audit_scheduler.last_future = value

    def _record_audit_status(
        self,
        article_numeric_id: int | None,
        status: str,
        reason: str,
        attempts: int,
        timeout_seconds: int | None = None,
        model: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        """Compatibility delegate (plan 060 Phase 7a)."""
        self.audit_scheduler.record_status(
            article_numeric_id,
            status,
            reason,
            attempts,
            timeout_seconds=timeout_seconds,
            model=model,
            endpoint=endpoint,
        )

    def _schedule_optional_audit(
        self,
        *,
        article_id: str,
        article_numeric_id: int | None,
        content: str,
        source_url: str,
        article_data: Dict[str, Any],
    ) -> None:
        """Compatibility delegate (plan 060 Phase 7a)."""
        self.audit_scheduler.schedule(
            auditor=self.auditor,
            executor=self.executor,
            # Late-bound so test-level patch.object(engine,
            # "_record_audit_status") still intercepts callback-time writes.
            status_recorder=lambda *args, **kwargs: self._record_audit_status(
                *args, **kwargs
            ),
            request=AuditRequest(
                article_id=article_id,
                article_numeric_id=article_numeric_id,
                content=content,
                source_url=source_url,
                article_data=article_data,
            ),
        )

    def _extract_slug(self, content: str, fallback_id: str) -> str:
        """Extract slug from frontmatter or generate fallback.

        Delegates to PublicationIdentityResolver.extract_slug — the single
        slug-extraction implementation (LAW-B5). All slug-extraction fixes
        land there. Kept as a thin wrapper so the finalize_slug
        extract_slug_fn hook and test-level monkeypatches keep working.
        """
        return PublicationIdentityResolver.extract_slug(content, fallback_id)

    def _has_quoted_date_only_frontmatter(self, content: str) -> bool:
        """
        Reject frontmatter when any key has a quoted date-only token (YYYY-MM-DD).
        Generic by key name; does not special-case `date`.
        """
        if not isinstance(content, str) or not content.startswith("---\n"):
            return False

        end_marker_idx = content.find("\n---", 4)
        if end_marker_idx == -1:
            return False

        frontmatter_block = content[4:end_marker_idx]
        return bool(QUOTED_DATE_ONLY_FRONTMATTER_RE.search(frontmatter_block))

    def _download_image(self, url: str, slug: str, target_dir: Path) -> str | None:
        """
        Downloads a remote image to the local assets directory.
        Returns the Astro-compatible local path (e.g. "~/assets/images/slug.jpg")
        or None if download fails.

        Compatibility delegate (plan 093): ArticleImageHandler.download owns
        all download policy (timeout, retries, extension map). Kept so the
        image_handler.resolve download_fn hook and test-level monkeypatches
        keep working.
        """
        return self.image_handler.download(url, slug, target_dir)

    def _normalize_article_payload(self, article: Any) -> Dict[str, Any]:
        """Convert contract objects and URL-like values into plain Python primitives."""
        if hasattr(article, "model_dump"):
            article = article.model_dump(mode="python")
        if not isinstance(article, dict):
            raise TypeError("Article payload must normalize to a dictionary")

        def normalize(value: Any) -> Any:
            if hasattr(value, "model_dump"):
                return normalize(value.model_dump(mode="python"))
            if isinstance(value, dict):
                return {str(key): normalize(item) for key, item in value.items()}
            if isinstance(value, list):
                return [normalize(item) for item in value]
            if isinstance(value, tuple):
                return [normalize(item) for item in value]
            if value is None or isinstance(value, (bool, int, float, str)):
                return value
            return str(value)

        return cast(Dict[str, Any], normalize(article))

    def _enforce_editorial_policy(
        self, article_id: str, cached_score: dict | None
    ) -> bool:
        """
        Enforces editorial policy deterministically and logs result.
        Returns True if allowed, False if blocked.
        """
        decision = "allowed"
        reason = "Non-blocking check passed (Fail-Open) or Score Sufficient"

        # The auditor is configured non-blocking ([editorial_auditor]
        # blocking = false, the repo default): its score is advisory and
        # must never gate publication. The policy threshold/caveats only
        # become gates when the auditor is explicitly configured blocking
        # (2026-08-12 regression: standard-mode threshold 8.0 blocked a
        # re-selected article with a cached 6.5 advisory score, even though
        # the auditor had already been allowed to publish it).
        if not getattr(self.auditor, "blocking", False):
            decision = "allowed"
            reason = "Auditor is non-blocking (config editorial_auditor.blocking=false); score advisory only"
            self._log_enforcement_decision(article_id, cached_score, decision, reason)
            return True

        try:
            # Fail-Open if no score available (Non-Blocking Auditor)
            # Using strict usage of 'is None'
            if cached_score is None:
                decision = "allowed"
                reason = "No Auditor score available (Non-blocking default)"
                return True

            epistemic = float(cached_score.get("epistemic_rigor_score", 0.0))

            # 1. Check Threshold
            if epistemic < self.policy.auditor_threshold:
                reason = f"Auditor Score {epistemic} < Threshold {self.policy.auditor_threshold}"
                logger.warning(f"Blocked by Editorial Policy (Auditor): {reason}")
                decision = "blocked"
                return False

            # 2. Check Caveats
            if self.policy.require_caveats:
                # STRICT: Default to False (block) if key usage is missing or uncertain
                # This overrides any previous logic that defaulted to True
                has_caveats = cached_score.get("has_proper_caveats", False)
                if has_caveats is not True:  # Strict bool check
                    reason = "Caveats Required but missing/false"
                    logger.warning(f"Blocked by Editorial Policy (Caveats): {reason}")
                    decision = "blocked"
                    return False

            return True

        except Exception as e:
            logger.error(f"Error enforcing policy for {article_id}: {e}")
            decision = "blocked"
            reason = f"Enforcement Error: {e}"
            return False

        finally:
            self._log_enforcement_decision(article_id, cached_score, decision, reason)

    def _log_enforcement_decision(
        self, article_id: str, score: dict | None, result: str, reason: str
    ):
        """Appends structured log of enforcement decision."""
        try:
            entry = {
                "timestamp": datetime.now().isoformat(),
                "article_id": article_id,
                "mode": self.policy.mode,
                "thresholds": {
                    "critic": self.policy.critic_threshold,
                    "auditor": self.policy.auditor_threshold,
                },
                "score": score,
                "result": result,
                "reason": reason,
                "policy_sha256": self.policy.policy_sha256,
            }

            # Atomic Append
            with open(self.enforcement_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")

        except Exception as e:
            logger.error(f"Failed to write enforcement log: {e}")

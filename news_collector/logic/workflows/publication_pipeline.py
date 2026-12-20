"""Workflow-layer owner of the publication process-mode pipeline (plan 106).

This module holds the publish-dispatch glue that used to live in the legacy
Streamlit entrypoint (`apps/refinery/main.py::main`): config load, LLM
preflight, engine build, manual-URL ingest wiring, source/target clones, export
selection/loading (including the plan-071 wrong-article guard), the file-scan
fallback, `RefineryEngine.process_articles`, and the `result`-dict merge.
It was extracted verbatim (same stages, same order, same `result` shape, same
own-`DatabaseManager` ownership, same blocking semantics) so that both callers
— the UI entrypoint and `PublicationRunWorkflow._run` — share one
implementation instead of duplicating correctness-critical logic.

LAW-B3: orchestration composes collaborators — this module authors no new
rules, thresholds, or error types; it only composes them.

Maintenance contract:

- This module is THE owner of publish-dispatch glue; future `main.py` /
  `serving` dispatch changes go through it.
- `apps/refinery/main.py::main` is a thin delegate over
  :func:`run_publication_pipeline`. When the Streamlit panel is retired, that
  delegation (not this pipeline) is what gets deleted.
"""

import asyncio
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import git
from noticiencias.config_manager import load_config

from news_collector.components.editorial import EditorAgent
from news_collector.components.publishing import GitHubPublisher
from news_collector.contracts.adapters import adapt_export_article_to_collector_payload
from news_collector.contracts.admin import AdminRunProgress
from news_collector.infrastructure.llm.model_registry import resolve_ollama_stage_models
from news_collector.logic.workflows.manual_ingest import ManualUrlIngestService
from news_collector.logic.workflows.refinery_engine import RefineryEngine
from news_collector.storage.database import DatabaseManager
from news_collector.system import create_system
from news_collector.system.bootstrap import preflight_llm_provider
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("Orchestrator")


def _notify_progress(
    listener: Optional[Callable[[AdminRunProgress], None]],
    *,
    phase_key: str,
    phase_index: int,
    step_key: str,
    step_status: str,
) -> None:
    if listener is None:
        return
    try:
        listener(
            AdminRunProgress(
                phase_key=phase_key,
                phase_index=phase_index,
                phase_count=6,
                step_key=step_key,
                step_status=step_status,  # type: ignore[arg-type]
            )
        )
    except Exception as exc:  # progress is advisory; never block publication
        logger.warning("Progress listener failed on {}: {}", step_key, exc)


# Repo root resolved from this file's package location
# (news_collector/logic/workflows/ -> parents[3]); the legacy UI entrypoint
# used parents[2] from its own location — same directory either way.
project_root = Path(__file__).resolve().parents[3]

PROCESSED_LOG_FILE = "processed_log.json"
TEMP_DIR = Path("temp")
SOURCE_DIR = TEMP_DIR / "source"
TARGET_DIR = TEMP_DIR / "target"


class ExportUnreadableError(RuntimeError):
    """A collector export exists but cannot be read as an export (plan 245).

    Distinct from "readable, no candidates": that is a legitimate ``noop``;
    an unreadable export is a failure the run must report.
    """


# DB_PATH = Path("refinery.db") # Deprecated


def _is_file_lock_error(exc: Exception) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror == 32:
        return True
    message = str(exc).lower()
    return (
        "being used by another process" in message
        or "utilizado por otro proceso" in message
    )


def _safe_clone_source_repo(
    git_handler: GitHubPublisher,
    repo_url: str,
    source_dir: Path,
) -> Path:
    try:
        git_handler.clone_repo(repo_url, source_dir)
        return source_dir
    except Exception as exc:
        if _is_file_lock_error(exc) and (source_dir / ".git").exists():
            logger.warning(
                "Source repo locked during cleanup; using existing clone at "
                f"{source_dir}. Error: {exc}"
            )
            return source_dir
        raise


TARGET_REPO_DEFAULT_BASE_BRANCH = "main"
# Untracked top-level paths the reuse path must never delete: `git clean -fdx`
# would drop the 400+ MB node_modules tree this reuse exists to keep.
TARGET_REPO_PRESERVED_DIRS = ("node_modules", ".astro", "dist")


def _normalized_git_url(url: str) -> str:
    """Host/path form of a git URL: credentials and a `.git` suffix stripped.

    The publisher clones with an auth URL
    (`https://x-access-token@github.com/owner/repo`), so the checkout's
    stored `origin` URL is compared in normalized form.
    """
    cleaned = (url or "").strip()
    if "://" in cleaned:
        scheme, rest = cleaned.split("://", 1)
        if "@" in rest:
            rest = rest.split("@", 1)[1]
        cleaned = f"{scheme}://{rest}"
    elif cleaned.startswith("git@") and ":" in cleaned:
        host, path = cleaned.split(":", 1)
        cleaned = f"ssh://{host[4:]}/{path}"
    cleaned = cleaned.rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned.lower()


def _target_checkout_matches_remote(repo: git.Repo, repo_url: str) -> bool:
    """True when the checkout's origin remote is the expected repository."""
    try:
        origin_url = repo.remotes.origin.url
    except (AttributeError, IndexError):
        return False
    return _normalized_git_url(origin_url) == _normalized_git_url(repo_url)


def _reset_target_checkout(
    git_handler: GitHubPublisher, repo: git.Repo, base_branch: str
) -> None:
    """Reset a reused checkout to ``origin/<base_branch>``, keeping caches.

    Deterministic pre-state for the next article: HEAD (re)attached to the
    base branch at the remote tip, tracked files equal to the remote, and
    untracked leftovers removed — except the dependency/build directories
    the reuse exists to keep (`git clean -fd`, never `-fdx`, plus explicit
    excludes for trees that are not always gitignored).
    """
    remote_ref = f"origin/{base_branch}"
    git_handler.fetch_remote(repo)
    if not any(ref.name == remote_ref for ref in repo.refs):
        raise RuntimeError(f"Missing remote base ref {remote_ref} after fetch")
    # Order matters: `reset --hard` first (it discards tracked modifications
    # WITHOUT touching untracked files), then attach HEAD to the base branch —
    # `git checkout -f <branch> <start-point>` would delete untracked
    # directories that are not in the way and drop cached build output.
    repo.git.reset("--hard", remote_ref)
    repo.git.checkout("-B", base_branch)
    clean_args = ["-fd"]
    for preserved in TARGET_REPO_PRESERVED_DIRS:
        clean_args += ["-e", preserved]
    repo.git.clean(*clean_args)


def _provision_target_repo(
    git_handler: GitHubPublisher, repo_url: str, target_dir: Path
) -> tuple[git.Repo, bool]:
    """Return a usable target checkout, reusing the existing one when healthy.

    Reuse-first (plan 133): wiping and cloning the frontend checkout for every
    article re-installs the whole npm toolchain (hundreds of MB) per publish
    for no reason. A checkout that is a git repo of the expected remote is
    fetched and reset to ``origin/<base>`` instead; anything else (missing,
    different remote, not a repo, reset failure) keeps the historical
    ``rmtree`` + clone path. Returns ``(repo, reused)``.
    """
    base_branch = (
        getattr(git_handler, "base_branch", "") or TARGET_REPO_DEFAULT_BASE_BRANCH
    )
    reuse_reason = "no_checkout"
    if target_dir.exists():
        candidate: Optional[git.Repo]
        try:
            candidate = git.Repo(target_dir)
        except (git.InvalidGitRepositoryError, git.NoSuchPathError):
            candidate = None
        reuse_reason = "not_a_git_checkout"
        if candidate is not None and _target_checkout_matches_remote(
            candidate, repo_url
        ):
            try:
                _reset_target_checkout(git_handler, candidate, base_branch)
            except Exception as exc:
                reuse_reason = f"reset_failed: {exc}"
                logger.warning(
                    f"Target checkout reuse failed ({exc}); re-cloning {target_dir}."
                )
            else:
                logger.info(
                    {
                        "event": "publication.target_repo.reused",
                        "reused": True,
                        "target_dir": str(target_dir),
                    }
                )
                return candidate, True
        elif candidate is not None:
            reuse_reason = "remote_mismatch"
        shutil.rmtree(target_dir, ignore_errors=True)
    logger.info(
        {
            "event": "publication.target_repo.reused",
            "reused": False,
            "target_dir": str(target_dir),
            "reason": reuse_reason,
        }
    )
    logger.info(f"Cloning Target Repo: {repo_url}")
    git_handler.clone_repo(repo_url, target_dir)
    return git.Repo(target_dir), False


def _load_article_from_db(
    db_manager: DatabaseManager, process_id: Optional[str]
) -> List[Dict[str, Any]]:
    """Load a single candidate article directly from SQLite by numeric ID.

    Removes the top-50 `latest_articles.json` bridge limitation for targeted
    single-article publication (`process_id`) while keeping contract conversion
    inside `news_collector.contracts.adapters`.
    """
    if not process_id or not hasattr(db_manager, "get_article_by_id"):
        return []
    try:
        numeric_id = int(str(process_id).strip())
    except (ValueError, TypeError):
        return []
    try:
        row = db_manager.get_article_by_id(numeric_id)
    except Exception as exc:
        logger.warning("Direct DB lookup failed for article {}: {}", numeric_id, exc)
        return []
    if row is None:
        return []
    if not isinstance(getattr(row, "title", None), str) or not isinstance(
        getattr(row, "url", None), str
    ):
        return []
    try:
        from news_collector.contracts.adapters import (
            adapt_article_to_export,
            adapt_export_article_to_collector_payload,
        )

        exported = adapt_article_to_export(row).model_dump()
        payload = adapt_export_article_to_collector_payload(exported)
        payload["id"] = numeric_id
        return [payload]
    except Exception as exc:
        logger.warning(
            "Direct DB adaptation failed for article {}: {}", numeric_id, exc
        )
        return []


def _export_identity_matches_db(
    art: Dict[str, Any], process_id: str, db_manager: DatabaseManager
) -> bool:
    """Wrong-article guard (plan 071): prove a `process_id`-matched export
    entry is the same article as the production DB row before publishing it.

    The committed export is built by CI against an ephemeral DB whose ids do
    not match production — without this check, publish-by-id refines and
    opens a PR for a completely different article (run 18 published the
    tortoise piece when asked for id 158).

    Returns True when identity is proven OR unverifiable (non-numeric id,
    DB access trouble, non-string fields — fail-open with a warning).
    Returns False only on proven mismatch or when the id is absent from
    the production DB.
    """
    try:
        numeric_id = int(str(process_id))
    except (ValueError, TypeError):
        return True
    try:
        row = db_manager.get_article_by_id(numeric_id)
    except Exception as exc:
        logger.warning(
            "Export identity check unavailable for id {} ({}); proceeding.",
            process_id,
            exc,
        )
        return True
    if row is None:
        logger.error(
            "Export identity check FAILED for id {}: no such article in the "
            "production DB. Refusing to publish from this export entry.",
            process_id,
        )
        return False
    for field in ("title", "url"):
        export_value = art.get(field)
        db_value = getattr(row, field, None)
        if not isinstance(export_value, str) or not isinstance(db_value, str):
            logger.warning(
                "Export identity check inconclusive for id {} (field {!r} "
                "not comparable); proceeding.",
                process_id,
                field,
            )
            continue
        if export_value.strip() != db_value.strip():
            logger.error(
                "Export identity check FAILED for id {}: export {!r} != DB "
                "{!r} (field {!r}). Refusing to publish from this export entry.",
                process_id,
                export_value[:120],
                db_value[:120],
                field,
            )
            return False
    return True


def _load_export_articles(  # noqa: C901
    export_path: Path,
    db_manager: DatabaseManager,
    process_id: Optional[str],
) -> List[Dict[str, Any]]:
    try:
        with open(export_path, "r", encoding="utf-8") as f:
            export_payload = json.load(f)
    except (OSError, ValueError) as exc:
        raise ExportUnreadableError(
            f"Failed to load collector export at {export_path}: {exc}"
        ) from exc

    schema_version_raw: Any = None
    contract_name = ""

    header_articles = export_payload
    if isinstance(export_payload, dict):
        schema_version_raw = export_payload.get("schema_version")
        contract_name = str(export_payload.get("contract", "")).strip()
        header_articles = export_payload.get("articles", [])
    elif isinstance(export_payload, list):
        # Legacy exports may be a raw list without a header object.
        schema_version_raw = 1

    if not isinstance(header_articles, list):
        raise ExportUnreadableError(
            f"Export payload has unexpected format at {export_path}: "
            f"{type(header_articles).__name__}"
        )

    try:
        schema_version = (
            int(schema_version_raw) if schema_version_raw is not None else None
        )
    except (TypeError, ValueError):
        logger.warning(
            "Export payload schema_version is invalid ({!r}). Treating payload as legacy v1.",
            schema_version_raw,
        )
        schema_version = 1

    is_legacy_export = schema_version == 1 or contract_name.endswith(".v1")
    if schema_version is None:
        logger.warning(
            "Export payload at {} has no schema_version. Assuming legacy v1 compatibility path.",
            export_path,
        )
        is_legacy_export = True
    elif is_legacy_export:
        logger.warning(
            "Legacy export schema detected at {} (schema_version={}, contract={}). Applying source_name->source_id compatibility mapping.",
            export_path,
            schema_version,
            contract_name or "n/a",
        )

    source_name_fallback_enabled = True  # Always enable fallback to prevent syncing sync crashes from corrupted payloads

    # Deterministic source identity resolver (source_name -> source_id).
    # Duplicate display names are excluded to avoid ambiguous mappings.
    from news_collector.config.sources import ALL_SOURCES

    source_name_to_id: Dict[str, str] = {}
    ambiguous_names: set[str] = set()
    for source_id, source_cfg in ALL_SOURCES.items():
        name = str(source_cfg.get("name", "")).strip()
        if not name:
            continue
        key = name.casefold()
        if key in ambiguous_names:
            continue
        existing = source_name_to_id.get(key)
        if existing and existing != source_id:
            ambiguous_names.add(key)
            source_name_to_id.pop(key, None)
            continue
        source_name_to_id[key] = source_id

    if ambiguous_names:
        logger.warning(
            "Detected ambiguous source display names in config; fallback source_name->source_id mapping disabled for {} names.",
            len(ambiguous_names),
        )

    articles = []
    for art in header_articles:
        art_id = str(art.get("id", art.get("title")))
        if process_id and str(art_id) != str(process_id):
            continue
        # Wrong-article guard (plan 071): a matching id is not enough —
        # CI-built exports carry ephemeral ids. Prove export entry and
        # production row are the same article or refuse it loudly.
        if (
            process_id
            and str(art_id) == str(process_id)
            and not _export_identity_matches_db(art, process_id, db_manager)
        ):
            continue

        try:
            art = adapt_export_article_to_collector_payload(
                art,
                source_name_to_id=(
                    source_name_to_id if source_name_fallback_enabled else None
                ),
            )
        except ValueError as exc:
            logger.error(
                "Invalid export payload for article {}: {} | keys={} | source_id={!r} | source={!r} | sourceId={!r} | source_url={!r} | source_name={!r} | source_slug={!r}",
                art_id,
                exc,
                sorted(art.keys()),
                art.get("source_id"),
                art.get("source"),
                art.get("sourceId"),
                art.get("source_url"),
                art.get("source_name"),
                art.get("source_slug"),
            )
            continue

        # Canonicalize source_name from the registry to avoid identity drift.
        resolved_source_id = str(art.get("source_id", "")).strip()
        canonical_source_cfg = ALL_SOURCES.get(resolved_source_id)
        canonical_source_name = ""
        if canonical_source_cfg:
            canonical_source_name = str(canonical_source_cfg.get("name", "")).strip()
            if canonical_source_name:
                incoming_name = str(art.get("source_name", "")).strip()
                if incoming_name != canonical_source_name:
                    logger.warning(
                        "Normalizing source_name for article {} from {!r} to canonical {!r} (source_id={}).",
                        art_id,
                        incoming_name or None,
                        canonical_source_name,
                        resolved_source_id,
                    )
                art["source_name"] = canonical_source_name

        # Check if already processed using Main DB. Uses in-flight-or-done: an
        # open PR (processing_status == "publishing", plan 021) or a real
        # deploy (published_url/published_at). A plain "completed" status is
        # NOT treated as done — scoring marks "completed" once scored, so a
        # scored-but-never-published article must still be selectable.
        try:
            numeric_id = int(art_id)
            if not process_id and db_manager.is_article_in_flight_or_done(numeric_id):
                continue
            # Plan 205: a final editorial rejection never re-enters, not even
            # by explicit id — the export on disk may predate the rejection.
            if _is_editorially_rejected(db_manager, numeric_id):
                logger.info(
                    "Skipping article {}: editorially rejected (plan 205).",
                    numeric_id,
                )
                continue
        except ValueError:
            # Plan 245: without a numeric id the in-flight and plan-205
            # rejection gates cannot run, so the entry is not a candidate.
            logger.warning(
                "Skipping export entry with non-numeric id {!r} at {}: "
                "publication gates need the database id.",
                art_id,
                export_path,
            )
            continue
        articles.append(art)
    return articles


def _is_editorially_rejected(db_manager: DatabaseManager, article_id: int) -> bool:
    """Plan 205 candidate guard. Fails open like the identity guard: a DB
    hiccup must not abort the whole batch, and a rejected article that slips
    through still faces every editorial check again."""
    try:
        return bool(db_manager.is_article_editorially_rejected(article_id))
    except Exception as exc:
        logger.warning(
            "Editorial-rejection lookup failed for article {}: {}", article_id, exc
        )
        return False


class _ExportLoader:
    """Loads exports for one selection pass and remembers which were unreadable."""

    def __init__(self, db_manager: DatabaseManager, process_id: Optional[str]):
        self._db_manager = db_manager
        self._process_id = process_id
        self.unreadable: List[str] = []
        self.readable_seen = False
        self.last_load_readable = False

    def load(self, path: Path) -> List[Dict[str, Any]]:
        self.last_load_readable = False
        try:
            loaded = _load_export_articles(path, self._db_manager, self._process_id)
        except ExportUnreadableError as exc:
            logger.error(str(exc))
            self.unreadable.append(str(exc))
            return []
        self.readable_seen = True
        self.last_load_readable = True
        return loaded


def _load_preferred_export(
    loader: _ExportLoader, preferred_path: Path
) -> List[Dict[str, Any]]:
    """Candidates from the explicitly requested export; raises if unreadable."""
    if not preferred_path.exists():
        logger.warning(f"Preferred export path does not exist: {preferred_path}")
        return []
    logger.info(f"Found Preferred export at {preferred_path}")
    articles = loader.load(preferred_path)
    if loader.unreadable:
        raise ExportUnreadableError(loader.unreadable[-1])
    if not articles:
        logger.info(
            "No candidate articles found in preferred export; checking other exports."
        )
    return articles


def _select_export_articles(
    cloned_path: Path,
    sibling_path: Path,
    db_manager: DatabaseManager,
    process_id: Optional[str],
    preferred_path: Optional[Path] = None,
) -> tuple[List[Dict[str, Any]], Optional[Path]]:
    """Pick candidates from the preferred, cloud and local exports, in order.

    Plan 245: an export with no candidates falls through to the next one, as
    before. An *unreadable* export is logged at error level and also falls
    through, except that an unreadable explicitly preferred export, or no
    readable export at all, raises :class:`ExportUnreadableError`.
    """
    loader = _ExportLoader(db_manager, process_id)
    if preferred_path:
        preferred_articles = _load_preferred_export(loader, preferred_path)
        if preferred_articles:
            return preferred_articles, preferred_path

    selected_path = None
    articles: List[Dict[str, Any]] = []
    if cloned_path.exists():
        logger.info(f"Found Cloud export at {cloned_path}")
        articles = loader.load(cloned_path)
        # Never report an unreadable export as the one inspected.
        selected_path = cloned_path if loader.last_load_readable else None
        if not articles:
            logger.info(
                "No candidate articles found in cloud export; checking local fallback."
            )

    if (not articles) and sibling_path.exists() and sibling_path != cloned_path:
        logger.info(f"Found Local Sibling export at {sibling_path}")
        fallback_articles = loader.load(sibling_path)
        if fallback_articles or (selected_path is None and loader.last_load_readable):
            articles = fallback_articles
            selected_path = sibling_path

    if loader.unreadable and not loader.readable_seen:
        raise ExportUnreadableError("; ".join(loader.unreadable))

    return articles, selected_path


def run_collector_script(
    source_dir: Path, fast_mode: bool = False, dry_run: bool = False
):
    """Runs the news collector direct via API."""
    logger.info(f"Starting News Collector (Direct API)... Dry Run: {dry_run}")

    try:
        # 1. Configuration
        config_override = {}
        if fast_mode:
            logger.info("FAST MODE: Desactivando análisis cognitivo profundo.")
            config_override["scoring_weights"] = {
                "source_credibility": 0.30,
                "recency": 0.30,
                "content_quality": 0.40,
                "cognitive_engagement": 0.0,
            }

        # 2. Initialize System
        system = create_system(config_override=config_override)

        if not system.initialize():
            # Plan 245: returning here would let the caller publish from
            # whatever export is already on disk.
            raise RuntimeError("Collector system initialization failed")

        # 3. Run Method Wrapper (Async to Sync)
        async def _run_and_export():
            try:
                # Run Collection
                await system.run_collection_cycle(dry_run=dry_run)

                # Export Logic - skip if dry_run? DB dry run generally means no persistence,
                # but we might still want to see what WOULD be exported.
                # Usually collection cycle dry_run returns results but doesn't db save.
                # Let's assume we proceed to export logic if we have results in mem?
                # System.export_articles reads from DB. So dry_run probably yields nothing in DB.

                if not dry_run:
                    target_export_path = (
                        project_root / "data/exports/latest_articles.json"
                    )

                    logger.info(f"Exporting results to {target_export_path}")

                    # Use unified system export
                    await asyncio.to_thread(
                        system.export_latest_articles,
                        file_path=target_export_path,
                        limit=50,
                    )
                else:
                    logger.info("Dry Run: Skipping JSON export (no DB changes).")

            finally:
                if hasattr(system, "shutdown"):
                    await system.shutdown()

        # 4. Handle Execution Loop
        try:
            asyncio.run(_run_and_export())
            logger.info("News Collector finished successfully.")
        except RuntimeError as e:
            if "loop" in str(e).lower():
                # If loop exists (e.g. Streamlit), try to schedule it?
                # Or use run_until_complete if we can access the loop?
                # For now, let's assume standard script execution or thread.
                # If we fail here, we might need nest_asyncio
                logger.error(f"Async loop conflict: {e}")
                raise
            raise

    except Exception:
        # Plan 245: the caller must not go on to publish from a stale export.
        logger.exception("Error running collector")
        raise


def validate_collector_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """S1 contract guard for publication payloads.

    Validates collector content only. Pipeline enrichment (primary sources,
    plans 228/230) is carried through verbatim so a resumed checkpoint keeps the
    exact evidence its draft was sealed against instead of failing the
    collector schema or triggering a new network resolution.
    """
    from news_collector.contracts.adapters import (
        split_pipeline_enrichment,
        strip_lifecycle_metadata,
    )
    from news_collector.contracts.collector import CollectorArticleModel

    contract, enrichment = split_pipeline_enrichment(strip_lifecycle_metadata(payload))
    validated = CollectorArticleModel.model_validate(contract).model_dump()
    return {**validated, **enrichment}


def run_publication_pipeline(  # noqa: C901
    fetch_only=False,
    process_id=None,
    article_url=None,
    dev=False,
    skip_visuals=False,
    export_path=None,
    fast_mode=False,
    process_new_content=False,
    dry_run=False,
    stage_listener=None,
    progress_listener=None,
    checkpoint_run_id: int | None = None,
    checkpoint_repository=None,
    db_manager=None,
    publication_date: date | None = None,
):
    """
    Workflow-layer entry point for the Noticiencias publication pipeline.

    Moved verbatim from `apps/refinery/main.py::main` (plan 106) — same
    stages, same order, same `result` shape, same own-`DatabaseManager`
    ownership, same blocking semantics. Both the legacy UI entrypoint (which
    delegates here) and `PublicationRunWorkflow._run` share this function.

    Args:
        fetch_only (bool): If True, only clones/pulls the source repo.
        process_id (str): Optional ID or Title to filter processing.
        article_url (str): Optional article URL for manual ingestion.
        dev (bool): If True, enables development features like mock data injection.
        export_path (str): Optional path to a specific JSON export to use.
        dry_run (bool): If True, simulates collection without saving to DB.
        stage_listener (callable): Optional `(article_id, stage, success)`
            hook fired after each recorded publication stage (live progress).

    Returns:
        dict: Execution capabilities summary or status.
    """
    _notify_progress(
        progress_listener,
        phase_key="prep",
        phase_index=0,
        step_key="publication_pipeline_setup",  # gitleaks:allow (progress step identifier, not a credential)
        step_status="running",
    )

    from news_collector.observability import llm_run_stats
    from news_collector.storage.publication_checkpoint_repository import (
        PublicationCheckpointRepository,
    )

    replay = (
        checkpoint_repository.load(checkpoint_run_id, str(process_id))
        if checkpoint_repository is not None
        and checkpoint_run_id is not None
        and process_id
        else None
    )
    if replay is not None and replay.status in {"succeeded", "failed"}:
        return {
            "status": "success" if replay.status == "succeeded" else "error",
            "processed_count": int(replay.status == "succeeded"),
            "editorial_completed_count": 1,
            "waiting_for_image_count": 0,
            "pr_url": replay.pr_url,
            "final_slug": replay.identity.final_slug,
            "message": "Reusing the recorded item outcome.",
        }
    own_checkpoint_run = False
    standalone_success = False
    llm_scope = llm_run_stats.begin_scope()  # this publication only (see RunScope)
    logger.info(f"Starting Noticiencias Refinery... (Dry Run={dry_run})")

    def merge_manual_ingest_context(base_result: dict[str, Any]) -> dict[str, Any]:
        if not manual_ingest_result:
            return base_result
        for key, value in manual_ingest_result.items():
            if key in {"status", "message", "processed_count"}:
                continue
            base_result[key] = value
        return base_result

    try:
        config = load_config()
    except Exception as e:
        logger.critical(f"Config Error: {e}")
        return {"status": "error", "message": str(e)}

    from news_collector.config import settings as config_settings

    # Updates the live RuntimeConfigSnapshot for other consumers; `config`
    # stays the full pydantic Config object (refresh_runtime_config()
    # returns the narrower snapshot, not the rich object this function
    # needs below for config.github/config.ollama/etc).
    config_settings.refresh_runtime_config(config)

    if not fetch_only and replay is None:
        llm_warnings = preflight_llm_provider(config=config, logger=logger)

        if not config_settings.LLM_SYSTEM_AVAILABLE:
            detail = (
                llm_warnings[-1]
                if llm_warnings
                else "LLM preflight failed before Refinery startup."
            )
            hint = (
                "Libera memoria del host, detén procesos persistentes de pruebas, "
                "o cambia a Gemini / un modelo local más pequeño."
            )
            logger.error(f"Refinery LLM preflight failed: {detail}")
            return {
                "status": "error",
                "message": f"LLM preflight failed: {detail}. {hint}",
                "processed_count": 0,
                "error_code": "llm_preflight_failed",
            }

    # Initialize Database
    own_db_manager = db_manager is None
    if own_db_manager:
        db_manager = DatabaseManager()

    git_handler = GitHubPublisher(config.github.token or "")
    resolved_models = resolve_ollama_stage_models(config, logger=logger)
    # api_url is only used by the OllamaProvider fallback; NVIDIA/Gemini providers
    # ignore it and read their credentials from config instead.
    editor_agent = EditorAgent(
        api_url=config.ollama.api_url,
        model=resolved_models["default"],
        translator_model=resolved_models["translator"],
        editor_model=resolved_models["editor"],
        headlines_model=resolved_models["headlines"],
        enrichment_model=resolved_models["enrichment"],
        config=config,
    )

    # Contract validator (module-level, injected into the Domain layer)
    # Initialize Engine
    engine = RefineryEngine(
        db_manager=db_manager,
        git_handler=git_handler,
        editor_agent=editor_agent,
        config=config,
        contract_validator=validate_collector_payload,
    )
    engine.stage_listener = stage_listener
    from news_collector.enrichment.primary_source_resolver import (
        resolve_primary_sources,
    )

    engine.primary_source_resolver = resolve_primary_sources
    engine.progress_listener = progress_listener

    try:
        source_dir = SOURCE_DIR
        manual_ingest_result = None
        preferred_export_path = None
        if export_path:
            preferred_export_path = Path(export_path).expanduser()
        if article_url:
            ingest_service = ManualUrlIngestService(
                db_manager,
                export_dir=project_root / "temp" / "manual_ingest",
            )
            manual_ingest_result = ingest_service.ingest(article_url)
            if manual_ingest_result.get("status") != "success":
                error_result = {
                    "status": "error",
                    "message": manual_ingest_result.get(
                        "message", "Manual URL ingestion failed."
                    ),
                    "processed_count": 0,
                }
                if manual_ingest_result.get("error_code"):
                    error_result["error_code"] = manual_ingest_result["error_code"]
                return merge_manual_ingest_context(error_result)
            process_id = str(manual_ingest_result["article_id"])
            preferred_export_path = Path(
                manual_ingest_result["export_path"]
            ).expanduser()
            logger.info(
                "Manual URL ingest ready for article {} using export {}",
                process_id,
                preferred_export_path,
            )
        db_direct_articles: list[dict[str, Any]] = []
        if (
            replay is None
            and process_id
            and preferred_export_path is None
            and not fetch_only
        ):
            db_direct_articles = _load_article_from_db(db_manager, process_id)

        skip_clone = (
            (
                preferred_export_path is not None
                and preferred_export_path.exists()
                and not fetch_only
            )
            or replay is not None
            or bool(db_direct_articles)
        )

        # 1. Clone Source Repo
        if skip_clone:
            logger.info(
                "Skipping source clone (preferred_export={}, db_direct={}, replay={})",
                preferred_export_path,
                bool(db_direct_articles),
                replay is not None,
            )
        else:
            try:
                source_dir = _safe_clone_source_repo(
                    git_handler, config.github.source_repo_url, source_dir
                )
            except Exception as e:
                logger.critical(f"Failed to clone source repo: {e}")
                return {
                    "status": "error",
                    "message": f"Failed to clone source repo: {e}",
                }

            logger.info("Source data synced successfully.")

        if fetch_only:
            logger.info("Fetch-only mode enabled. Exiting.")
            return {"status": "success", "message": "Source data synced."}

        # 2. Run News Collector (if available) -> Generates new data in SOURCE_DIR/data
        # SKIP if process_id is set (Refine Only Mode) to separate workflows
        if not process_id and replay is None:
            try:
                run_collector_script(SOURCE_DIR, fast_mode=fast_mode, dry_run=dry_run)
            except Exception as e:
                logger.critical(f"Collector run failed; not publishing: {e}")
                return {
                    "status": "error",
                    "message": f"Collector run failed: {e}",
                }
        else:
            logger.info(f"Skipping Collector (Refine Only Mode for ID: {process_id})")

        # Manual Injection for Testing
        data_dir = source_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        # Check if we need to inject a mock file
        # Only if dev mode is enabled
        existing_files = list(data_dir.glob("*.md")) + list(data_dir.glob("*.json"))
        if not existing_files and dev:
            logger.info("Injecting MOCK article for testing (Dev Mode)...")
            mock_file = data_dir / "mock_article.md"
            with open(mock_file, "w", encoding="utf-8") as f:
                f.write(
                    "# Breakthrough in Fusion Energy\\n\\nScientists at the National Ignition Facility have achieved net energy gain in a fusion reaction for the second time, proving the viability of this localized star power. The experiment produced 3.15 megajoules of energy from 2.05 megajoules of laser energy delivered to the target."
                )
            logger.info(f"Created mock file: {mock_file}")

        # Find candidate files (md or json)
        # Recursively find files
        articles_to_process: list[dict[str, Any]] = []

        # Check for Collector Export (Primary Source)
        # 1. Look in Cloned Repo (Cloud Source)
        CLONED_EXPORT_PATH = source_dir / "data/exports/latest_articles.json"

        # 2. Look in repo-local export path (same runtime root as config.toml)
        collector_path = project_root

        SIBLING_EXPORT_PATH = collector_path / "data/exports/latest_articles.json"

        selected_export_path = None

        if replay is None and (
            (preferred_export_path is not None and preferred_export_path.exists())
            or CLONED_EXPORT_PATH.exists()
            or SIBLING_EXPORT_PATH.exists()
        ):
            try:
                articles_to_process, selected_export_path = _select_export_articles(
                    CLONED_EXPORT_PATH,
                    SIBLING_EXPORT_PATH,
                    db_manager,
                    process_id,
                    preferred_path=preferred_export_path,
                )
            except ExportUnreadableError as e:
                logger.critical(f"Collector export unreadable: {e}")
                return {"status": "error", "message": str(e)}
            if selected_export_path:
                logger.info(f"Using export at {selected_export_path}")
            logger.info(
                f"Loaded {len(articles_to_process)} new articles from JSON export."
            )

        if replay is not None:
            articles_to_process = [replay.article]
            logger.info(
                "Resuming article {} from its durable source snapshot",
                replay.article_id,
            )

        if not articles_to_process and process_id and replay is None:
            articles_to_process = db_direct_articles or _load_article_from_db(
                db_manager, process_id
            )
            if articles_to_process:
                logger.info(
                    "Loaded article {} directly from database (bypassing top-50 export cap).",
                    process_id,
                )

        # Fallback / Supplemental: Source Repo Files
        # Priority: Search ONLY in 'data' directory (standard output location)
        # We do NOT fallback to root to avoid picking up repo metadata (labels.md, etc)
        # ONLY load file artifacts if NO export was found OR if we didn't find the requested ID yet
        if not articles_to_process:  # noqa: SIM102
            if data_dir.exists():
                # Files to ignore (exact matches and patterns)
                IGNORED_FILES = {
                    "README.md",
                    "CHANGELOG.md",
                    "CONTRIBUTING.md",
                    "SECURITY.md",
                    "AGENTS.md",
                    "LICENSE",
                    "CODE_OF_CONDUCT.md",
                    "requirements.txt",
                    "labels.md",
                    "missing.md",
                    "pr_plan.md",
                    "Makefile",
                    "Dockerfile",
                }

                for ext in ["*.md", "*.json"]:
                    for file_path in data_dir.rglob(ext):
                        if file_path.name in IGNORED_FILES:
                            continue
                        if "test" in file_path.parts:
                            continue

                        # Filtering Logic
                        # If process_id is set, we check if filename matches.
                        # Note: filenames might not be IDs, so this is tricky.
                        # We will assume process_id can match filename too.
                        if process_id and process_id not in file_path.name:
                            continue

                        # Check DB
                        if db_manager.is_processed(file_path.name) and not process_id:
                            continue

                        # Read content
                        try:
                            with open(file_path, "r", encoding="utf-8") as f:
                                content = f.read()

                            articles_to_process.append(
                                {
                                    "title": file_path.name,
                                    "content": content,
                                    "source_name": "File System",
                                    # Use filename as ID for tracking
                                    "id": file_path.name,
                                }
                            )
                        except Exception as e:
                            logger.error(f"Error reading file {file_path}: {e}")

        logger.info(f"Total candidate content items: {len(articles_to_process)}")

        if not articles_to_process:
            if process_id:
                message = (
                    f"No se encontraron artículos para el ID solicitado ({process_id})."
                )
            else:
                message = "No se encontraron artículos para procesar."
            if selected_export_path:
                message = f"{message} Export revisado: {selected_export_path}"
            logger.warning(
                f"{message} (process_id={process_id}, "
                f"preferred_export={preferred_export_path}, "
                f"cloud_export_exists={CLONED_EXPORT_PATH.exists()}, "
                f"sibling_export_exists={SIBLING_EXPORT_PATH.exists()})"
            )
            return {"status": "noop", "message": message, "processed_count": 0}

        # Update: If process_id is set, we expect EXACTLY 1 item usually, but list is fine.
        # If NO process_id is set (Bulk Mode), we might want to LIMIT for safety or testing.
        if not process_id and articles_to_process:
            # LIMIT FOR BULK MODE: Process only the first items to avoid infinite loops or costs
            # User requested manual selection anyway, so bulk mode might arguably just process 1 or 5.
            limit = 5
            articles_to_process = articles_to_process[:limit]
            logger.info(f"BULK MODE: Limiting to first {limit} item(s)")

        if not process_new_content and not process_id:
            logger.info("Auto-processing disabled. New articles saved to inbox.")
            return {
                "status": "success",
                "message": f"{len(articles_to_process)} articles collected. Ready for review.",
                "processed_count": 0,
            }

        if checkpoint_repository is None:
            checkpoint_repository = PublicationCheckpointRepository(db_manager)
            try:
                checkpoint_run_id = checkpoint_repository.standalone(
                    [str(a["id"]) for a in articles_to_process],
                    publication_date=publication_date,
                )
            except Exception as exc:
                logger.error("Could not acquire durable publication slot: {}", exc)
                return {
                    "status": "error",
                    "processed_count": 0,
                    "error_code": "publication_slot_unavailable",
                    "message": str(exc),
                }
            own_checkpoint_run = True
        engine.checkpoint_repository = checkpoint_repository
        engine.checkpoint_run_id = checkpoint_run_id
        if publication_date is not None:
            engine.publication_date = publication_date
        elif checkpoint_run_id is not None and hasattr(
            checkpoint_repository, "get_publication_date"
        ):
            engine.publication_date = checkpoint_repository.get_publication_date(
                checkpoint_run_id
            )

        last_error = None
        processed_count = 0

        # Initialize Target Repo (reuse the healthy checkout, else clone it)
        target_repo_obj = None
        try:
            target_repo_obj, _ = _provision_target_repo(
                git_handler, config.github.target_repo_url, TARGET_DIR
            )

            # Configure User
            with target_repo_obj.config_writer() as git_config:
                git_config.set_value("user", "name", config.github.user_name)
                git_config.set_value("user", "email", config.github.user_email)

        except Exception as e:
            logger.critical(f"Failed to clone/init target repo: {e}")
            return {
                "status": "error",
                "message": f"Critical Git Error: {e}",
                "processed_count": 0,
            }

        _notify_progress(
            progress_listener,
            phase_key="prep",
            phase_index=0,
            step_key="publication_pipeline_setup",  # gitleaks:allow (progress step identifier, not a credential)
            step_status="completed",
        )

        try:
            if articles_to_process:
                summary = engine.process_articles(
                    articles_to_process, target_repo_obj, TARGET_DIR
                )
                processed_count = summary["processed_count"]
                if summary["errors"]:
                    last_error = summary["errors"][-1]
                    logger.warning(f"Engine reported {len(summary['errors'])} errors.")
        except Exception as e:
            logger.error(f"Engine execution failed: {e}")
            return {
                "status": "error",
                "message": f"Engine failed: {e}",
                "processed_count": 0,
            }

        except KeyboardInterrupt:
            logger.warning(
                "\n\nRefinery stopped by user (Ctrl+C). Exiting gracefully..."
            )
            return {"status": "cancelled", "processed_count": processed_count}

        logger.info("Refinery pass complete.")

        # LLM health of the editing phase (same report as the collection run).
        from news_collector.observability.llm_run_report import emit_run_report

        emit_run_report(emit=logger.info, export_path=None, scope=llm_scope)

        pending = summary.get("waiting", []) if articles_to_process else []
        if pending:
            result = {
                "status": "waiting_for_image",
                "processed_count": processed_count,
                "editorial_completed_count": summary.get(
                    "editorial_completed_count", 0
                ),
                "waiting_for_image_count": len(pending),
                "waiting": pending,
                "message": "Edición completada · esperando imagen",
                **pending[0],
            }
            if own_checkpoint_run:
                checkpoint_repository.park(checkpoint_run_id, result)
            return merge_manual_ingest_context(result)

        if processed_count == 0 and last_error:
            error_message = (
                last_error.get("message")
                if isinstance(last_error, dict)
                else str(last_error)
            )
            result = {
                "status": "error",
                "message": f"Error procesando artículo: {error_message}",
                "processed_count": 0,
            }
            if isinstance(last_error, dict) and last_error.get("error_code"):
                result["error_code"] = last_error["error_code"]
            return merge_manual_ingest_context(result)

        standalone_success = processed_count > 0
        result = {
            "status": "success",
            "processed_count": processed_count,
            "editorial_completed_count": summary.get(
                "editorial_completed_count", processed_count
            ),
            "waiting_for_image_count": 0,
        }
        return merge_manual_ingest_context(result)
    finally:
        if own_checkpoint_run:
            checkpoint_repository.finish_standalone(
                checkpoint_run_id, standalone_success
            )
        engine.close()
        if own_db_manager and hasattr(db_manager, "close"):
            db_manager.close()


def run_publication_batch(  # noqa: C901 - explicit per-item replay, error and wait outcomes
    article_ids: "list[int]",
    *,
    skip_visuals: bool = False,
    stage_listener: Any = None,
    progress_listener: Any = None,
    on_item_start: Any = None,
    checkpoint_run_id: int | None = None,
    checkpoint_repository=None,
) -> Dict[str, Any]:
    """Thin batch fan-out over :func:`run_publication_pipeline` (plan 109).

    Runs one Refine-Only pass per id, sequentially, collecting an explicit
    per-item outcome for each (LAW-B6: continue-on-error with per-item
    reporting — one bad article never aborts the rest). Identity stays
    deterministic per article (LAW-B5): re-running the same batch reuses
    each article's canonical slug, never mints a new one.

    Each pipeline call builds its own collaborators (config, editor agent,
    DB manager), so per-item cost is ~1x a single publish; the cap
    (``BATCH_MAX_IDS``, owned by ``contracts/admin.py``) bounds worst-case
    run time. No new abstraction, no change to the single-article path.
    """
    from news_collector.contracts.admin import BATCH_MAX_IDS
    from news_collector.contracts.publication_checkpoint_adapters import (
        publication_item_from_result,
    )

    ids = list(article_ids or [])
    if not ids or len(ids) > BATCH_MAX_IDS:
        raise ValueError(f"article_ids must hold 1..{BATCH_MAX_IDS} ids")

    # Materialize one UTC calendar date for standalone batches so items never
    # split across 00:00 UTC mid-batch (Plan 267, LAW-B5).
    batch_publication_date = (
        datetime.now(timezone.utc).date() if checkpoint_repository is None else None
    )

    items: "list[Dict[str, Any]]" = []
    for index, article_id in enumerate(ids):
        if on_item_start is not None:
            on_item_start(index, len(ids), article_id)
        recorded = (
            checkpoint_repository.outcomes(checkpoint_run_id).get(str(article_id))
            if checkpoint_repository is not None
            else None
        )
        try:
            if recorded is not None and recorded.status in {"succeeded", "failed"}:
                items.append({**recorded.model_dump(), "article_id": article_id})
                continue
            result = run_publication_pipeline(
                process_id=str(article_id),
                skip_visuals=skip_visuals,
                stage_listener=stage_listener,
                progress_listener=progress_listener,
                **(
                    {
                        "checkpoint_run_id": checkpoint_run_id,
                        "checkpoint_repository": checkpoint_repository,
                    }
                    if checkpoint_repository is not None
                    else {"publication_date": batch_publication_date}
                ),
            )
        except Exception as exc:  # per-item crash -> explicit failed item
            logger.error(
                "Batch item {} crashed (continuing with the rest): {}",
                article_id,
                exc,
            )
            result = {
                "status": "error",
                "message": f"Batch item crashed: {exc}",
                "processed_count": 0,
                "error_code": "batch_item_crashed",
            }
        if checkpoint_repository is not None:
            checkpoint_repository.save_outcome(
                checkpoint_run_id, publication_item_from_result(str(article_id), result)
            )
        ok = result.get("status") == "success" and bool(result.get("processed_count"))
        items.append(
            {
                "article_id": article_id,
                "status": (
                    "succeeded"
                    if ok
                    else (
                        "waiting_for_image"
                        if result.get("status") == "waiting_for_image"
                        else "failed"
                    )
                ),
                "processed_count": int(result.get("processed_count") or 0),
                "message": result.get("message"),
                "error_code": result.get("error_code"),
                "editorial_completed_count": result.get(
                    "editorial_completed_count", int(ok)
                ),
                "image_reason": result.get("image_reason"),
                "image_brief_slug": result.get("image_brief_slug"),
                "pr_url": result.get("pr_url"),
            }
        )

    succeeded = sum(1 for item in items if item["status"] == "succeeded")
    waiting = sum(1 for item in items if item["status"] == "waiting_for_image")
    if waiting:
        status = "waiting_for_image"
    elif succeeded == len(items):
        status = "success"
    elif succeeded:
        status = "partial"
    else:
        status = "error"
    summary: Dict[str, Any] = {
        "status": status,
        "processed_count": succeeded,
        "succeeded_count": succeeded,
        "failed_count": len(items) - succeeded - waiting,
        "waiting_for_image_count": waiting,
        "editorial_completed_count": sum(
            item["editorial_completed_count"] for item in items
        ),
        "total_count": len(items),
        "items": items,
    }
    if status == "error":
        summary["error_code"] = "batch_no_items_succeeded"
        summary["message"] = "No batch item produced a PR (see items)."
    return summary

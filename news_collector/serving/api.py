"""
Module role: Provides a FastAPI HTTP surface for retrieving ranked articles and checking subsystem health.

Inputs:
- HTTP query parameters for filtering articles (source, topic, date bounds, pagination).
- Database manager dependencies injected via FastAPI.

Outputs:
- JSON payloads structuring paginated article lists, filters, metadata, and cursors.
- Readiness and health probe status dictionaries.

Side effects:
- Issues SQLAlchemy queries against the database for fetching articles, score logs, and health status.

Invariants:
- Uses deterministic sorting (descending score, collected date, and ID) enabling cursor-based pagination.
- Validates date range logic consistently, ensuring the start date never exceeds the end date.
- Employs base64 url-safe encoding and decoding for opaque cursor payload serialization.

Failure modes:
- Raises HTTP 400 exceptions if cursor formats are malformed.
- Raises HTTP 503 if the database is unavailable during readiness probes.
- Answers HTTP 503 with ``error_code=published_content_unavailable`` when the
  published-content routes run without their deployment capability (a git
  binary plus a frontend checkout or a clone the process can make).
"""

from __future__ import annotations

import base64
import contextlib
import hmac
import json
import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Literal,
    Optional,
    Sequence,
    Tuple,
    Union,
    cast,
)
from urllib.parse import urlparse

from dateutil import parser as date_parser
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from noticiencias.config_manager import (
    default_config_path,
    default_env_path,
    load_config,
)
from sqlalchemy import and_, func, or_, select
from sqlalchemy.engine import Row as RowType
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from news_collector.config import settings as config_settings
from news_collector.config.runtime import is_explicit_development
from news_collector.config.settings import get_runtime_config, runtime_data_path
from news_collector.contracts.adapters import project_source
from news_collector.contracts.admin import (
    AdminAnalyticsEnvelope,
    AdminArticleDetail,
    AdminArticleListEnvelope,
    AdminArticleListItem,
    AdminArticlePagination,
    AdminAuditStatusUpdate,
    AdminBulkResetFailure,
    AdminBulkResetRequest,
    AdminBulkResetResult,
    AdminCollectRequest,
    AdminCollectStarted,
    AdminCollectStatus,
    AdminConfigSnapshot,
    AdminContentEnvelope,
    AdminDashboardHealthEnvelope,
    AdminMutationResult,
    AdminPromptsEnvelope,
    AdminPublicationRunStatus,
    AdminPublishBatchRequest,
    AdminPublishBatchStarted,
    AdminPublishProgress,
    AdminPublishRequest,
    AdminPublishStarted,
    AdminPublishStatus,
    AdminQualityAggregate,
    AdminQualityReadability,
    AdminQualityRecentEnvelope,
    AdminQualityRunItem,
    AdminQualityStageItem,
    AdminRejectRequest,
    AdminRunHistoryEnvelope,
    AdminRunHistoryItem,
    AdminRunProgress,
    AdminRunStatus,
    AdminRunType,
    AdminSourceHealthEnvelope,
    AdminSourceHealthIngestResult,
    AdminSourceListEnvelope,
    AdminSourceListItem,
    AdminSourceToggleRequest,
    AdminSourceUpsert,
    AdminWebhookReceipt,
    AdminWebhookReceiptEnvelope,
)
from news_collector.contracts.source_health import (
    SourceHealthRecord,
    SourceHealthSnapshot,
)
from news_collector.editorial.primary_sources import screen_blocks
from news_collector.enrichment.primary_source_screen import SCREEN_KEY, screen_label
from news_collector.logic.workflows import published_coverage
from news_collector.logic.workflows.collection_run_workflow import CollectionRunWorkflow
from news_collector.logic.workflows.publication_run_workflow import (
    PublicationRunWorkflow,
)
from news_collector.logic.workflows.published_coverage import (
    Coverage,
    PublishedPost,
    candidate_dois,
    find_doi_coverage,
    find_similar_post,
    in_flight_dois,
    load_published_posts,
)
from news_collector.logic.workflows.source_catalog_workflow import (
    SourceCatalogMutationRejected,
    SourceCatalogWorkflow,
)
from news_collector.serving.admin_images import build_router
from news_collector.serving.admin_reader_reports import (
    build_router as build_reader_report_router,
)
from news_collector.serving.bounded_body import bounded_body_route
from news_collector.serving.dashboard_health import build_dashboard_health
from news_collector.storage.database import DatabaseManager, get_database_manager
from news_collector.storage.models import Article, ScoreLog, WorkflowRun
from news_collector.storage.source_health_snapshot import write_source_health_snapshot
from news_collector.utils.logger import get_logger
from news_collector.utils.pydantic_compat import get_pydantic_module

logger = get_logger().create_module_logger("serving.api")

# Collector export artifact consumed by the admin source-health endpoint.
# Overridable in tests via monkeypatch.
# None means "<paths.data_dir>/exports/source_health.json" (the path the
# SessionReporter writes); tests may pin a path.
ADMIN_SOURCE_HEALTH_PATH: Optional[str] = None


def _admin_source_health_path() -> Path:
    if ADMIN_SOURCE_HEALTH_PATH is not None:
        return Path(ADMIN_SOURCE_HEALTH_PATH)
    return runtime_data_path("exports", "source_health.json")


SOURCE_HEALTH_STALE_AFTER = timedelta(hours=96)
SOURCE_HEALTH_MAX_BODY_BYTES = 1024 * 1024

# Plan 148: static admin reads (prompts.yaml, sources.yaml, the source-health
# export) are cached by (path, mtime_ns, size) so page reloads stop re-reading
# and re-parsing files that only change when an operator saves them. A
# module-level dict is the whole mechanism — no TTLs, no threads, no new
# dependency (LAW-B9). Invalidation is by key comparison only. Caveat: if an
# edit lands within the same mtime tick AND keeps the size identical, the old
# value persists until the next real change; acceptable for these read-only
# admin views.
_STATIC_FILE_CACHE: Dict[Tuple[str, Optional[int], Optional[int]], Any] = {}
_CONFIG_CACHE: Dict[str, Tuple[Any, Any]] = {}


def _file_signature(path: Path) -> Optional[Tuple[int, int]]:
    """Return ``(mtime_ns, size)`` for *path*, or None when it is absent."""
    try:
        stat_result = path.stat()
    except OSError:
        return None
    return (stat_result.st_mtime_ns, stat_result.st_size)


def _cached_file_value(path: Path, loader: Callable[[], Any]) -> Any:
    """Memoize a file-derived value for the admin read path.

    Keyed by ``(str(path), mtime_ns, size)``; ``loader`` runs only on a miss.
    The cached object is shared between requests and must be treated as
    read-only by every caller — nothing served from here is handed to a
    consumer that mutates it. Missing files are keyed with a ``None``
    signature, so the value is recomputed as soon as the file appears.
    """
    signature = _file_signature(path)
    key = (
        str(path),
        signature[0] if signature else None,
        signature[1] if signature else None,
    )
    if key in _STATIC_FILE_CACHE:
        return _STATIC_FILE_CACHE[key]
    value = loader()
    _STATIC_FILE_CACHE[key] = value
    return value


def _config_cache_key() -> Tuple[Any, ...]:
    """Cache key for ``load_config()`` on the admin read path (plan 148).

    Includes the loader itself so a monkeypatched ``load_config`` (tests) is
    never served a value cached from a different loader, plus every file the
    default resolution reads: ``config.toml``, the ``.env`` beside it, and
    the repo-root ``.env``.
    """
    config_path = default_config_path()
    env_candidate = config_path.parent / ".env"
    default_env = default_env_path()
    return (
        load_config,
        str(config_path),
        _file_signature(config_path),
        str(env_candidate),
        _file_signature(env_candidate),
        str(default_env),
        _file_signature(default_env),
    )


def _start_image_autogen(workflow: Any) -> Any:
    """Plan 202: start the hero-image generator when enabled in config."""
    import threading

    cfg = load_config().image_autogen
    if not cfg.enabled:
        return None
    from news_collector.infrastructure.llm.factory import get_provider
    from news_collector.logic.workflows.image_autogen import (
        CodexImageTool,
        ImageAutoGenerator,
        start_autogen_thread,
    )
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    generator = ImageAutoGenerator(
        store=ImageBriefStore(workflow.data_dir),
        checkpoints=workflow._checkpoints,
        tool=CodexImageTool(cfg.codex_bin, cfg.timeout_seconds),
        provider_factory=lambda: get_provider(
            purpose="image_brief", timeout=300, max_tokens=4096
        ),
        state_dir=Path(workflow.data_dir) / "image-autogen",
        max_attempts=cfg.max_attempts,
    )
    stop = threading.Event()
    start_autogen_thread(generator, stop, cfg.interval_seconds)
    logger.info(
        "Image autogen enabled (Codex imagegen, max {} attempts)", cfg.max_attempts
    )
    return stop


def _load_config_cached() -> Any:
    """``load_config()`` memoized for ``GET /v1/admin/config``.

    The cached Config is shared mutable state: it exists only to render a
    fresh ``AdminConfigSnapshot`` and must never be returned to a caller or
    mutated. Process-environment overrides are deliberately not part of the
    key — they are fixed for the life of the serving process (changing them
    requires a restart, same as the save contract's ``restart_required_keys``).
    """
    key = _config_cache_key()
    entry = _CONFIG_CACHE.get("config")
    if entry is not None and entry[0] == key:
        return entry[1]
    config = load_config()
    _CONFIG_CACHE["config"] = (key, config)
    return config


def _merge_circuit_into_health_record(
    record: Dict[str, Any], circuits: Dict[str, Any]
) -> Dict[str, Any]:
    """Attach live circuit-breaker state to one export health record.

    Pure read-path composition (plan 110): export files predate the merge
    or cover sources with no DB row, so every circuit field stays optional
    and datetimes are ISO-formatted (the contract carries strings, and the
    endpoint must never 500 on a naive/aware mix). Unknown source ids and
    malformed circuit entries leave the record untouched.
    """
    source_id = record.get("source_id")
    circuit = circuits.get(source_id) if isinstance(source_id, str) else None
    if not isinstance(circuit, dict):
        return record
    merged = dict(record)
    status = circuit.get("status")
    if status is not None:
        merged["circuit_status"] = str(status)
    retry_at = circuit.get("next_retry_at")
    if retry_at is not None:
        merged["circuit_next_retry_at"] = (
            retry_at.isoformat() if hasattr(retry_at, "isoformat") else str(retry_at)
        )
    failures = circuit.get("consecutive_failures")
    if isinstance(failures, bool):
        pass
    elif isinstance(failures, int):
        merged["circuit_consecutive_failures"] = failures
    return merged


def _parse_source_health_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = date_parser.isoparse(value)
        except (OverflowError, TypeError, ValueError):
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_source_health_records(raw_sources: Any) -> List[SourceHealthRecord]:
    if isinstance(raw_sources, dict):
        if not raw_sources:
            raise ValueError("source health export contains no sources")
        records: List[SourceHealthRecord] = []
        for source_key in sorted(raw_sources):
            record = SourceHealthRecord.model_validate(raw_sources[source_key])
            if source_key != record.source_id:
                raise ValueError("source health mapping key does not match source_id")
            records.append(record)
        return records
    if isinstance(raw_sources, list) and raw_sources:
        records = [SourceHealthRecord.model_validate(record) for record in raw_sources]
        records.sort(key=lambda record: record.source_id)
        return records
    raise ValueError("source health export has an invalid sources field")


def _source_health_snapshot_freshness(
    generated_at_value: Any,
    records: List[SourceHealthRecord],
    *,
    now: datetime | None = None,
) -> Tuple[Literal["available", "stale"], datetime | None]:
    generated_at = _parse_source_health_timestamp(generated_at_value)
    if generated_at is None:
        timestamps = [
            timestamp
            for record in records
            if (timestamp := _parse_source_health_timestamp(record.last_run))
            is not None
        ]
        generated_at = max(timestamps, default=None)

    current_time = now or datetime.now(timezone.utc)
    if generated_at is not None and generated_at > current_time + timedelta(minutes=5):
        raise ValueError("source health timestamp is in the future")
    freshness: Literal["available", "stale"] = (
        "stale"
        if generated_at is None
        or current_time - generated_at > SOURCE_HEALTH_STALE_AFTER
        else "available"
    )
    return freshness, generated_at


# Plan 151: the three published-content routes (GET /v1/admin/content,
# DELETE /v1/admin/content/{refinery_id}, POST /v1/admin/content/bulk-reset)
# read the frontend repository through GitPython. That is a *local-admin*
# capability: it needs a git binary and a frontend checkout (or a clone the
# process can make). The hosted serving image (Dockerfile.serving) ships
# neither, so the capability is probed before the lazy import and reported as
# an explicit 503 instead of an ImportError-driven 500.
PUBLISHED_CONTENT_UNAVAILABLE_CODE = "published_content_unavailable"
PUBLISHED_CONTENT_REQUIREMENT = (
    "the local admin stack: a git binary and a frontend checkout"
)

# Same working-tree location the three handlers below pass as temp_target_dir.
_PUBLISHED_CONTENT_TEMP_TARGET_DIR = Path("temp/refinery_target")


def _published_content_unavailable_response(missing: str) -> JSONResponse:
    """503 naming the missing requirement — no internal paths, no tracebacks."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": (
                "Published content is unavailable in this deployment. This "
                f"route requires {PUBLISHED_CONTENT_REQUIREMENT} "
                f"(missing here: {missing})."
            ),
            "error_code": PUBLISHED_CONTENT_UNAVAILABLE_CODE,
        },
    )


def _published_content_missing_requirement(
    *,
    target_repo_url: str,
    collector_repo_root: Path,
    temp_target_dir: Path,
    extra_candidates: Optional[Iterable[Path]] = None,
) -> Optional[str]:
    """Name what the published-content routes lack, or None when they can run.

    Cheap and deterministic: no network, no clone, no subprocess. The checkout
    lookup is the module's own resolution (``find_local_target_checkout``), so
    there is no second source of truth. A missing checkout is deliberately
    *not* a missing capability — with a git binary the module clones one on
    demand when a target repository is configured, which is the documented
    local-admin flow.
    """
    if shutil.which("git") is None:
        return "a git executable"
    try:
        from news_collector.logic.workflows.published_content import (
            POSTS_SUBPATH,
            find_local_target_checkout,
        )
    except ImportError:
        # git is on PATH but GitPython still refuses to initialise it.
        return "a working git installation"

    try:
        local_checkout = find_local_target_checkout(
            target_repo_url,
            collector_repo_root=collector_repo_root,
            extra_candidates=extra_candidates,
        )
    except OSError:
        local_checkout = None

    if local_checkout is not None:
        return None
    if (temp_target_dir / POSTS_SUBPATH).exists():
        return None
    if str(target_repo_url or "").strip():
        # No working tree yet: the module clones one on demand.
        return None
    return "a configured frontend repository"


# processing_status values the admin triage queue can filter by. Must stay a
# subset of storage PROCESSING_STATUS_VALUES (models.py) — values outside the
# DB CHECK can never match.
_ADMIN_VALID_STATUSES = frozenset(
    {"pending", "publishing", "rejected", "completed", "validated"}
)

if TYPE_CHECKING:  # pragma: no cover - typing-only imports
    from pydantic import BaseModel, Field, field_validator, model_validator
else:
    _pydantic = get_pydantic_module()
    BaseModel = _pydantic.BaseModel
    Field = _pydantic.Field
    field_validator = _pydantic.field_validator
    model_validator = _pydantic.model_validator

ValidationError = get_pydantic_module().ValidationError


class ArticleListParams(BaseModel):
    """Validated query parameters for listing ranked articles."""

    source: Optional[List[str]] = Field(default=None, alias="source")
    topic: Optional[List[str]] = Field(default=None, alias="topic")
    date_from: Optional[datetime] = Field(default=None, alias="date_from")
    date_to: Optional[datetime] = Field(default=None, alias="date_to")
    page_size: int = Field(default=20, ge=1, le=50, alias="page_size")
    cursor: Optional[str] = Field(default=None, alias="cursor")

    @field_validator("source", "topic", mode="before")
    def _normalize_list(cls, value: Any) -> Optional[List[str]]:  # noqa: D401
        """Allow repeated or comma-separated query values."""
        if value is None:
            return None
        values: List[str] = []
        if isinstance(value, (list, tuple)):
            seq: Iterable[str] = value
        else:
            seq = [value]
        for item in seq:
            if not isinstance(item, str):
                raise ValueError("invalid list entry")
            parts = [part.strip() for part in item.split(",") if part.strip()]
            values.extend(parts)
        return values or None

    @field_validator("date_from", "date_to", mode="before")
    def _parse_datetime(cls, value: Any) -> Optional[datetime]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            parsed = value
        else:
            try:
                parsed = date_parser.isoparse(str(value))
            except (ValueError, TypeError) as exc:
                raise ValueError("invalid datetime format") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    @model_validator(mode="after")
    def _validate_date_range(self) -> "ArticleListParams":
        if self.date_to is not None and self.date_from is not None:  # noqa: SIM102
            if self.date_to < self.date_from:
                raise ValueError("date_to must be greater than or equal to date_from")
        return self


class ArticleResponse(BaseModel):
    id: int
    title: str
    summary: Optional[str]
    url: str
    source: Dict[str, Any]
    category: Optional[str]
    topics: List[str]
    published_at: Optional[datetime]
    collected_at: Optional[datetime]
    final_score: Optional[float]
    score_components: Optional[Dict[str, float]]
    why_ranked: List[str]


class RelatedSourceResponse(BaseModel):
    id: str
    name: str


class RelatedArticleResponse(BaseModel):
    id: int
    title: str
    source: RelatedSourceResponse
    url: str
    score: Optional[float]


class PaginationResponse(BaseModel):
    next_cursor: Optional[str]
    has_more: bool
    page_size: int
    returned: int


class ArticlesEnvelope(BaseModel):
    data: List[ArticleResponse]
    pagination: PaginationResponse
    filters: Dict[str, Any]
    meta: Dict[str, Any]


def _decode_cursor(raw_cursor: str) -> Tuple[float, datetime, int]:
    try:
        decoded = base64.urlsafe_b64decode(raw_cursor.encode("utf-8")).decode("utf-8")
        score_part, collected_part, id_part = decoded.split("|")
        score = float(score_part)
        collected = datetime.fromisoformat(collected_part)
        if collected.tzinfo is None:
            collected = collected.replace(tzinfo=timezone.utc)
        return score, collected, int(id_part)
    except Exception as exc:  # pragma: no cover - defensive branch
        raise HTTPException(status_code=400, detail="Invalid cursor") from exc


def _encode_cursor(row: RowType) -> str:
    score = row.final_score or 0.0
    collected = row.collected_date or datetime.now(timezone.utc)
    payload = f"{score!r}|{collected.isoformat()}|{row.article_id}"
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("utf-8")


def _extract_topics_from_metadata(metadata: Any, keywords: Any) -> List[str]:
    """Extract topics from an article's metadata dict (JSON column value)."""
    meta: Dict[str, Any] = metadata if isinstance(metadata, dict) else {}
    enrichment = meta.get("enrichment") if isinstance(meta, dict) else {}
    topics = enrichment.get("topics") if isinstance(enrichment, dict) else None
    if isinstance(topics, (list, tuple)):
        return [str(topic) for topic in topics]
    keyword_list: List[Any] = keywords if isinstance(keywords, list) else []
    return [str(keyword) for keyword in keyword_list] if keyword_list else []


def _summarize_why_ranked(  # noqa: C901
    row: RowType,
) -> List[str]:
    score_log: Any = {"score_explanation": row.score_explanation}
    if isinstance(score_log.get("score_explanation"), dict):
        explanation = score_log["score_explanation"]
        strengths = explanation.get("key_strengths")
        if isinstance(strengths, list) and strengths:
            return [str(item) for item in strengths][:3]
        breakdown = explanation.get("component_breakdown", {})
        factors: List[str] = []
        if isinstance(breakdown, dict):
            for component in breakdown.values():
                component_factors = (
                    component.get("factors") if isinstance(component, dict) else None
                )
                if isinstance(component_factors, list):
                    factors.extend(str(factor) for factor in component_factors)
        if factors:
            return factors[:3]
    components: Dict[str, Any] = (
        row.score_components if isinstance(row.score_components, dict) else {}
    )
    if isinstance(components, dict) and components:
        ordered = sorted(
            components.items(),
            key=lambda item: (item[1] if isinstance(item[1], (int, float)) else 0.0),
            reverse=True,
        )
        summaries = []
        for name, value in ordered[:3]:
            try:
                score_value = float(value)
            except (TypeError, ValueError):
                score_value = 0.0
            summaries.append(
                f"{name.replace('_', ' ').title()} score {score_value:.2f}"
            )
        if summaries:
            return summaries
    return ["Ranked by editorial scorer"]


def _latest_score_log_subquery(session):
    """Select one latest ScoreLog ID per article, breaking timestamp ties by ID."""
    latest_calculated = (
        session.query(
            ScoreLog.article_id.label("article_id"),
            func.max(ScoreLog.calculated_at).label("latest_calculated"),
        )
        .group_by(ScoreLog.article_id)
        .subquery()
    )
    return (
        session.query(
            ScoreLog.article_id.label("article_id"),
            func.max(ScoreLog.id).label("latest_id"),
        )
        .join(
            latest_calculated,
            and_(
                ScoreLog.article_id == latest_calculated.c.article_id,
                ScoreLog.calculated_at == latest_calculated.c.latest_calculated,
            ),
        )
        .group_by(ScoreLog.article_id)
        .subquery()
    )


def _apply_topic_filters(query, topics: Sequence[str]):
    if not topics:
        return query
    topics_json = func.coalesce(
        func.json_extract(Article.article_metadata, "$.enrichment.topics"),
        "",
    )
    for topic in topics:
        pattern = f'"{topic}"'
        query = query.filter(func.instr(topics_json, pattern) > 0)
    return query


def _build_article_payload(row: RowType) -> Dict[str, Any]:
    """Build the article payload from an explicit-projection row (plan 045).

    The row carries exactly the columns the response needs — no full ORM
    hydration of Article/ScoreLog entities.
    """
    topics = _extract_topics_from_metadata(row.article_metadata, row.keywords)
    return {
        "id": row.article_id,
        "title": row.title,
        "summary": row.summary,
        "url": row.url,
        "source": project_source(row),
        "category": row.category,
        "topics": topics,
        "published_at": row.published_date,
        "collected_at": row.collected_date,
        "final_score": row.final_score,
        "score_components": row.score_components,
        "why_ranked": _summarize_why_ranked(row),
    }


_EXPORT_ARTIFACT_PATH = Path("data/exports/latest_articles.json")


def load_export_candidate_scores(
    path: Optional[Path] = None,
) -> Dict[int, float]:
    """`{article_id: score}` for the current `latest_articles.json` shortlist.

    This is the set an editor can "Refine & Publish" by id — same source the
    Streamlit panel's publish dropdown reads. Missing/unreadable export → an
    empty map (publish-by-id simply unavailable until the next collection).
    Reads the module-level `_EXPORT_ARTIFACT_PATH` at call time (tests patch it).
    """
    path = path or _EXPORT_ARTIFACT_PATH
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    articles = payload.get("articles") if isinstance(payload, dict) else payload
    if not isinstance(articles, list):
        return {}
    scores: Dict[int, float] = {}
    for art in articles:
        if not isinstance(art, dict):
            continue
        try:
            scores[int(art["id"])] = float(
                art.get("score") or art.get("final_score") or 0.0
            )
        except (KeyError, TypeError, ValueError):
            continue
    return scores


# Plan 237: summary fields the run-history list may expose, per run type.
_RUN_SUMMARY_FIELDS = {
    "collection": frozenset(
        {
            "sources_processed",
            "articles_collected",
            "articles_scored",
            "selected_count",
            "exported_count",
        }
    ),
    "publication": frozenset(
        {
            "processed_count",
            "editorial_completed_count",
            "waiting_for_image_count",
            "failure_class",
            "final_slug",
            "pr_url",
        }
    ),
}


def _safe_run_summary(run_type: str, summary: Any) -> Dict[str, Any]:
    """Allow-listed scalar summary fields only: no nested or free-form data."""
    if not isinstance(summary, dict):
        return {}
    allowed = _RUN_SUMMARY_FIELDS.get(run_type, frozenset())
    return {
        key: value
        for key, value in summary.items()
        if key in allowed
        and (value is None or isinstance(value, (bool, int, float, str)))
    }


def _iso_or_none(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _run_history_item(row: WorkflowRun) -> AdminRunHistoryItem:
    metadata = row.run_metadata if isinstance(row.run_metadata, dict) else {}
    stored_events = metadata.get("progress_events")
    progress = metadata.get("progress")
    return AdminRunHistoryItem(
        run_id=str(row.id),
        run_type=cast(AdminRunType, row.run_type),
        status=cast(AdminPublicationRunStatus, row.status),
        started_at=row.started_at.isoformat(),
        finished_at=_iso_or_none(row.finished_at),
        heartbeat_at=_iso_or_none(row.heartbeat_at),
        active=row.status in ("queued", "running"),
        error_code=row.error_code,
        error=row.error_detail,
        summary=_safe_run_summary(row.run_type, metadata.get("summary")),
        progress=(
            AdminRunProgress.model_validate(progress)
            if isinstance(progress, dict)
            else None
        ),
        event_count=len(stored_events) if isinstance(stored_events, list) else 0,
        events_truncated=bool(metadata.get("progress_events_truncated")),
    )


@dataclass(frozen=True)
class _CoverageContext:
    """Plan 252: published posts and open-PR DOIs, read once per request."""

    posts: List[PublishedPost]
    in_flight: Dict[str, int]


def _load_coverage_context(manager: Any) -> Optional[_CoverageContext]:
    """None when coverage cannot be read: triage keeps working, the gate decides."""
    try:
        posts_dir = published_coverage.PUBLICATION_POSTS_DIR
        posts = load_published_posts(posts_dir) if posts_dir.is_dir() else []
        return _CoverageContext(posts=posts, in_flight=in_flight_dois(manager))
    except Exception as exc:  # noqa: BLE001 - logged; the refinery gate still blocks
        logger.error("Plan 252: cobertura no disponible en triage: {!r}", exc)
        return None


def _covered_shortlist_ids(
    session: Any, export_scores: Dict[int, float], coverage: Optional[_CoverageContext]
) -> List[int]:
    """Shortlist ids whose study a published post or an open PR already reports."""
    if coverage is None or not export_scores:
        return []
    rows = (
        session.query(Article.id, Article.doi, Article.article_metadata)
        .filter(Article.id.in_(tuple(export_scores)))
        .all()
    )
    return [
        int(row.id)
        for row in rows
        if find_doi_coverage(
            candidate_dois(
                {"doi": row.doi, "article_metadata": row.article_metadata or {}}
            ),
            coverage.posts,
            in_flight=coverage.in_flight,
            own_id=row.id,
        )
    ]


def _coverage_signals(
    row: RowType, coverage: Optional[_CoverageContext]
) -> tuple[Optional[Coverage], Optional[tuple[str, float]]]:
    if coverage is None:
        return None, None
    article = {"doi": row.doi, "article_metadata": row.article_metadata or {}}
    covered = find_doi_coverage(
        candidate_dois(article),
        coverage.posts,
        in_flight=coverage.in_flight,
        own_id=row.article_id,
    )
    similar = find_similar_post(row.title or "", coverage.posts, own_id=row.article_id)
    return covered, similar


def _build_admin_list_item(
    row: RowType,
    export_scores: Optional[Dict[int, float]] = None,
    coverage: Optional[_CoverageContext] = None,
) -> AdminArticleListItem:
    """Build an admin triage-row payload from an explicit-projection row.

    Same projection discipline as ``_build_article_payload`` (plan 045):
    the query selects exactly the columns used here, so no full ORM
    hydration happens for the list.
    """
    topics = _extract_topics_from_metadata(row.article_metadata, row.keywords)
    metadata = row.article_metadata or {}
    refinery_id = (metadata.get("publication") or {}).get("refinery_id")
    scores = export_scores or {}
    export_score = scores.get(row.article_id)
    # "Refine & publish" candidates = in the current export shortlist AND not
    # already in flight / deployed. This mirrors
    # ArticleRepository.is_article_in_flight_or_done exactly: `publishing`
    # means an open PR, `published_url`/`published_at` mean a real deploy.
    # Plain `completed` does NOT disqualify — the scoring phase marks an
    # article `completed` as soon as it is scored, so a scored-but-never-
    # published article is exactly what an editor wants to publish.
    screen = metadata.get(SCREEN_KEY) if isinstance(metadata, dict) else None
    covered, similar = (
        _coverage_signals(row, coverage) if export_score is not None else (None, None)
    )
    publishable = (
        export_score is not None
        and (row.processing_status or "") not in ("publishing", "rejected")
        and row.published_url is None
        and row.published_at is None
        and not screen_blocks(screen)
        and covered is None
    )
    return AdminArticleListItem(
        id=row.article_id,
        title=row.title,
        summary=row.summary,
        url=row.url,
        source=project_source(row),
        category=row.category,
        topics=topics,
        published_at=row.published_date,
        collected_at=row.collected_date,
        final_score=row.final_score,
        score_components=row.score_components,
        why_ranked=_summarize_why_ranked(row),
        processing_status=row.processing_status,
        error_message=row.error_message,
        published_url=row.published_url,
        refinery_id=refinery_id,
        publishable=publishable,
        export_score=export_score,
        primary_source_status=screen_label(screen),
        covered_by=covered.covered_by if covered else None,
        covered_doi=covered.doi if covered else None,
        possible_duplicate_of=similar[0] if similar else None,
        possible_duplicate_score=similar[1] if similar else None,
    )


def _as_str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _attach_similar_groups(items: List[AdminArticleListItem]) -> None:
    """Set per-page near-duplicate group fields in place (plan 111).

    Runtime grouping over the returned page only (ranked order preserved,
    so the master is the highest-scored member). Ungrouped rows keep
    None fields. Never raises: grouping is advisory UI sugar, and a
    similarity failure must not 500 the triage queue.
    """
    try:
        from news_collector.utils.similarity import group_similar_articles

        payloads = [
            {"id": item.id, "title": item.title, "summary": item.summary}
            for item in items
        ]
        groups = group_similar_articles(payloads)
    except Exception as exc:
        logger.warning(
            "Similar-group pass failed (triage continues ungrouped): {}", exc
        )
        return
    by_id = {item.id: item for item in items}
    for group in groups:
        size = len(group.member_ids)
        for member_id in group.member_ids:
            row = by_id.get(member_id)
            if row is not None:
                row.similar_group_id = group.group_id
                row.similar_group_size = size


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    return int(value) if isinstance(value, int) else None


def _quality_readability_from_stages(stages: Any) -> Optional[AdminQualityReadability]:
    """Pull the plan-065 `readability` stage details out of a persisted
    attempt summary. Anything unexpected (older runs, partial writes)
    yields None — never raises."""
    if not isinstance(stages, list):
        return None
    for stage in stages:
        if not isinstance(stage, dict) or stage.get("name") != "readability":
            continue
        details = stage.get("details")
        if not isinstance(details, dict):
            return None
        return AdminQualityReadability(
            ifsz=_as_float(details.get("ifsz")),
            ifh=_as_float(details.get("ifh")),
            grade=_as_str(details.get("grade")),
            suitability=_as_float(details.get("suitability")),
            words=_as_int(details.get("words")),
            sentences=_as_int(details.get("sentences")),
        )
    return None


def _quality_stages_from_summary(
    summary: Dict[str, Any],
) -> List[AdminQualityStageItem]:
    stages = summary.get("stages")
    if not isinstance(stages, list):
        return []
    items: List[AdminQualityStageItem] = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        details = stage.get("details")
        items.append(
            AdminQualityStageItem(
                name=str(stage.get("name") or "unknown"),
                success=bool(stage.get("success", False)),
                details=details if isinstance(details, dict) else {},
            )
        )
    return items


def _quality_audit_states(
    session: Any, article_ids: List[int]
) -> tuple[Dict[int, str], bool]:
    """Batch-read latest auditor verdicts (`article_metadata.audit.state`)
    for quality rows. Returns ``(states, unavailable)``: a DB failure never
    breaks the review page, but it must surface as unavailable rather than
    render as "no audit ran"."""
    if not article_ids:
        return {}, False
    states: Dict[int, str] = {}
    try:
        rows = (
            session.query(Article.id, Article.article_metadata)
            .filter(Article.id.in_(article_ids))
            .all()
        )
    except SQLAlchemyError:
        logger.warning("Failed to read audit states for quality rows", exc_info=True)
        return {}, True
    for article_id, metadata in rows:
        if not isinstance(metadata, dict):
            continue
        audit = metadata.get("audit")
        if isinstance(audit, dict) and isinstance(audit.get("state"), str):
            states[int(article_id)] = str(audit["state"])
    return states, False


def _build_quality_run_item(row: Any) -> AdminQualityRunItem:
    """Build one quality-review row from a `WorkflowRun` ORM entity.

    The run summary lives in `run_metadata.summary` (written by
    `PublicationRunWorkflow`); every field is optional because older runs
    and interrupted runs may carry partial or no summaries.
    """
    metadata = getattr(row, "run_metadata", None)
    summary = metadata.get("summary") if isinstance(metadata, dict) else None
    if not isinstance(summary, dict):
        summary = {}
    article_id = summary.get("article_id")
    stages = _quality_stages_from_summary(summary)
    return AdminQualityRunItem(
        run_id=int(row.id),
        status=str(row.status or "unknown"),
        started_at=row.started_at.isoformat() if row.started_at else None,
        finished_at=row.finished_at.isoformat() if row.finished_at else None,
        article_id=(
            str(article_id)
            if article_id is not None and not isinstance(article_id, bool)
            else None
        ),
        article_url=_as_str(summary.get("article_url")),
        final_slug=_as_str(summary.get("final_slug")),
        output_filename=_as_str(summary.get("output_filename")),
        pr_url=_as_str(summary.get("pr_url")),
        failure_class=_as_str(summary.get("failure_class")),
        error=_as_str(row.error_detail) or _as_str(summary.get("message")),
        readability=_quality_readability_from_stages(summary.get("stages")),
        stages=stages,
    )


# Plan 123 — operator-editable config surface (mirrors the GET
# /v1/admin/config snapshot). Everything else in Config (database URLs,
# filesystem paths, extra LLM endpoints, secrets, ...) is never merged from
# an admin POST; see _normalize_config_payload.
_ADMIN_CONFIG_ALLOWLIST: Dict[str, frozenset] = {
    "app": frozenset({"environment", "debug", "timezone"}),
    "github": frozenset({"user_name", "source_repo_url", "target_repo_url"}),
    "ollama": frozenset(
        {
            "model",
            "translator_model",
            "editor_model",
            "headlines_model",
            "enrichment_model",
        }
    ),
    "scoring": frozenset({"weights"}),
}
# Full on-disk config serializes to ~11KB; 128KB leaves ample headroom for
# legitimate patches while bounding abuse (plan 123).
_ADMIN_CONFIG_MAX_BYTES = 128 * 1024
# prompts.yaml serializes to ~45KB; 512KB bounds abuse with headroom.
_ADMIN_PROMPTS_MAX_BYTES = 512 * 1024
_ADMIN_PROMPTS_MAX_KEYS = 100


def _validate_prompts_payload(prompts: Dict[str, Any]) -> None:
    """Enforce the plan-123 bounds on an admin prompts save (422/413).

    Keys must be non-empty names (capped count); every value must be a
    prompt-body object; the serialized total must fit the byte cap.
    """
    if len(prompts) > _ADMIN_PROMPTS_MAX_KEYS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Prompts rejected: too many entries ({len(prompts)}, "
                f"limit {_ADMIN_PROMPTS_MAX_KEYS})"
            ),
        )
    for name, body in prompts.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 64:
            raise HTTPException(
                status_code=422,
                detail=f"Prompts rejected: invalid prompt name {name!r}",
            )
        if not isinstance(body, dict):
            raise HTTPException(
                status_code=422,
                detail=f"Prompts rejected: prompt '{name}' must be an object",
            )
    serialized_len = len(json.dumps(prompts, default=str))
    if serialized_len > _ADMIN_PROMPTS_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"Prompts payload too large ({serialized_len} bytes, "
                f"limit {_ADMIN_PROMPTS_MAX_BYTES})"
            ),
        )


def _validate_publish_article_url(raw_url: str) -> str:
    """Pre-enqueue gate for POST /v1/admin/publish article_url (plan 123).

    Step 4 proved `start()` dispatches to a background thread: without this
    gate a malformed/blocked URL returns 202 and fails async. This mirrors
    `manual_ingest.ingest()`'s format + safety checks so a bad URL is a
    synchronous 422 before any run is enqueued. Raises HTTPException(422).
    """
    from news_collector.utils.security import validate_url_safety
    from news_collector.utils.url_canonicalizer import canonicalize_url

    canonical = canonicalize_url(raw_url.strip()) or ""
    if not canonical or not urlparse(canonical).hostname:
        raise HTTPException(status_code=422, detail="Invalid article_url.")
    try:
        validate_url_safety(canonical)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"Blocked article_url: {exc}"
        ) from exc
    return canonical


def _check_config_payload_size(payload: Dict[str, Any]) -> None:
    """Reject oversize admin config payloads before any merge (413)."""
    serialized_len = len(json.dumps(payload, default=str))
    if serialized_len > _ADMIN_CONFIG_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"Config payload too large ({serialized_len} bytes, "
                f"limit {_ADMIN_CONFIG_MAX_BYTES})"
            ),
        )


def _normalize_config_section(
    key: str,
    value: Any,
    *,
    known_sections: set,
    normalized: Dict[str, Any],
    dropped_sections: list,
    dropped_keys: list,
) -> None:
    """Fold one top-level payload entry into `normalized` (plan 123).

    Snapshot aliases move under app.*; read-only extras are dropped;
    allowlisted sections merge (unknown keys within them are dropped);
    known-but-privileged sections are dropped; foreign keys raise 422.
    """
    if key in ("sources", "meta"):
        return
    if key in ("environment", "debug", "timezone"):
        app_section = dict(normalized.get("app", {}))
        app_section[key] = value
        normalized["app"] = app_section
        return
    allowed_keys = _ADMIN_CONFIG_ALLOWLIST.get(key)
    if allowed_keys is None:
        if key in known_sections:
            dropped_sections.append(key)
            return
        raise HTTPException(
            status_code=422, detail=f"Config rejected: unknown section '{key}'"
        )
    if not isinstance(value, dict):
        raise HTTPException(
            status_code=422,
            detail=f"Config rejected: section '{key}' must be an object",
        )
    kept = {k: v for k, v in value.items() if k in allowed_keys}
    dropped_keys.extend(f"{key}.{k}" for k in value if k not in allowed_keys)
    if kept:
        merged_section = dict(normalized.get(key, {}))
        merged_section.update(kept)
        normalized[key] = merged_section


def _normalize_config_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a config-save payload into the full Config shape.

    Accepts both a PARTIAL patch (any ALLOWLISTED section dicts) and the
    sanitized snapshot returned by GET /v1/admin/config: top-level
    environment/debug/timezone move under app.*, `sources`/`meta` (read-only
    extras) are dropped, and empty-string optional model names become None
    (the form renders None optionals as ""). Secrets (github.token,
    nvidia/gemini api_key) are never accepted.

    Plan 123 — bounded write surface: only the operator-editable allowlist
    below is merged. Known Config sections outside the allowlist (database,
    paths, llm_endpoints, ...) are DROPPED with a warning (never merged),
    so a full-config POST round-trips without persisting privileged changes.
    Truly foreign top-level keys, non-dict section values, and oversize
    payloads are rejected loudly (422/413).
    """
    from noticiencias.config_manager import Config as _Config

    _check_config_payload_size(payload)

    for section in ("github", "nvidia", "gemini"):
        if isinstance(payload.get(section), dict):
            for key in ("token", "api_key"):
                payload[section].pop(key, None)

    known_sections = set(_Config.model_fields)
    dropped_sections: list[str] = []
    dropped_keys: list[str] = []
    normalized: Dict[str, Any] = {}
    for key, value in payload.items():
        _normalize_config_section(
            key,
            value,
            known_sections=known_sections,
            normalized=normalized,
            dropped_sections=dropped_sections,
            dropped_keys=dropped_keys,
        )

    if dropped_sections or dropped_keys:
        logger.warning(
            "Admin config save ignored non-operator-editable entries "
            "(sections: {}; keys: {}) — allowlist: {}",
            sorted(set(dropped_sections)),
            sorted(set(dropped_keys)),
            sorted(_ADMIN_CONFIG_ALLOWLIST),
        )

    for section in ("ollama", "gemini", "nvidia"):
        if isinstance(normalized.get(section), dict):
            normalized[section] = {
                k: (None if v == "" else v) for k, v in normalized[section].items()
            }
    return normalized


# Plan 142: inbound webhook bodies are bounded before validation and
# persistence. Real frontend envelopes are a few KB (one diagnostic per
# Content Guard check; the deploy callback is a single diagnostic), so 2 MiB
# is generous headroom that no legitimate CI payload reaches — while a caller
# holding the shared key can no longer grow webhook_receipts without bound.
_WEBHOOK_MAX_BODY_BYTES = 2 * 1024 * 1024


def _webhook_payload_too_large(size: int, limit: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Webhook payload too large ({size} bytes, limit {limit})",
    )


def verify_webhook_token(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> None:
    """Verify Bearer token against WEBHOOK_API_KEY env var (constant-time).

    Plan 021: fails closed outside the explicit "development" environment
    tier (reusing the existing ``environment``/``is_production``/
    ``is_staging`` runtime config, not inventing a new concept) when no key
    is configured — the previous unconditional fail-open made the webhook
    unauthenticated by default in any deployed environment that simply
    forgot to set ``WEBHOOK_API_KEY``.
    """
    webhook_api_key = os.environ.get("WEBHOOK_API_KEY", "")
    if not webhook_api_key:
        runtime = get_runtime_config()
        if not is_explicit_development(runtime.environment):
            logger.error(
                "WEBHOOK_API_KEY is not set outside the 'development' "
                "environment (environment={}) — refusing unauthenticated "
                "webhook access.",
                runtime.environment,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Webhook authentication is not configured for this environment",
            )
        logger.warning(
            "WEBHOOK_API_KEY is not set and environment is 'development' — "
            "serving webhook requests WITHOUT authentication. "
            "Set the key and a non-development environment tier in production."
        )
        return  # explicit development-only fail-open

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Use: Bearer <token>",
        )
    if not hmac.compare_digest(token, webhook_api_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid webhook API key",
        )


# The GUI polls admin endpoints every ~2 s; warn once per process, not per request.
_admin_open_warning_emitted = False


def verify_admin_token(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> None:
    """Verify Bearer token against ADMIN_API_KEY env var (constant-time).

    Same fail-closed semantics as ``verify_webhook_token`` (plan 021), with a
    distinct credential so the admin surface is never reachable with the
    frontend CI webhook key. Outside the explicit "development" environment
    tier an unset key refuses all admin access (503).
    """
    admin_api_key = os.environ.get("ADMIN_API_KEY", "")
    if not admin_api_key:
        runtime = get_runtime_config()
        if not is_explicit_development(runtime.environment):
            logger.error(
                "ADMIN_API_KEY is not set outside the 'development' "
                "environment (environment={}) — refusing unauthenticated "
                "admin access.",
                runtime.environment,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Admin authentication is not configured for this environment",
            )
        global _admin_open_warning_emitted
        if not _admin_open_warning_emitted:
            _admin_open_warning_emitted = True
            logger.warning(
                "ADMIN_API_KEY is not set and environment is 'development' — "
                "serving admin requests WITHOUT authentication. "
                "Set the key and a non-development environment tier in production."
            )
        return  # explicit development-only fail-open

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Use: Bearer <token>",
        )
    if not hmac.compare_digest(token, admin_api_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin API key",
        )


def verify_source_health_ingest_token(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> None:
    """Authorize source-health replacement with its dedicated Bearer token."""
    ingest_token = os.environ.get("SOURCE_HEALTH_INGEST_TOKEN", "")
    if not ingest_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Source-health ingestion is not configured",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Use: Bearer <token>",
        )
    if not hmac.compare_digest(token, ingest_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid source-health ingestion token",
        )


def _access_status(args: tuple[Any, ...]) -> int | None:
    """First integer-looking status code in uvicorn access-record args."""
    for candidate in args:
        if isinstance(candidate, bool):
            continue
        if isinstance(candidate, int):
            return candidate
        if isinstance(candidate, str) and candidate.isdigit():
            return int(candidate)
    return None


class _StatusPollAccessFilter(logging.Filter):
    """Drop successful uvicorn access lines for the GUI's status polls."""

    _QUIET_PATHS = (
        "/v1/admin/publish/status",
        "/v1/admin/collect/status",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn access records carry (client, method, path, version,
        # status, ...): drop only positively-identified successful
        # polls; errors and unknown shapes always pass through.
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path = str(args[2]).split("?", 1)[0]
            if path in self._QUIET_PATHS:
                status = _access_status(args[3:])
                return status is None or status >= 400
        return True


def _install_status_poll_access_filter() -> None:
    """Silence uvicorn access lines for the GUI's status polls.

    The desk polls ``/v1/admin/*/status`` every few seconds per active run;
    each poll is a healthy 200 that drowns real traffic in the access log.
    Errors still surface (non-2xx pass through; the app logs failures
    itself). Idempotent: TestClient-based suites call ``create_app`` often.
    """

    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _StatusPollAccessFilter) for f in access_log.filters):
        access_log.addFilter(_StatusPollAccessFilter())


def _raise_for_source_catalog_result(result: Any) -> None:
    """Map a SourceCatalogMutationResult to its HTTP contract (Phase 4b).

    `ok` returns; the new failure paths are `catalog_locked` (409, retry),
    `validation_failed` (422, same contract as request-model validation),
    `not_found` (404) and the server-side `db_sync_failed` /
    `reconciliation_required` (500).
    """
    if result.status == "ok":
        return
    if result.status == "not_found":
        raise HTTPException(status_code=404, detail=result.detail or "Source not found")
    if result.status == "validation_failed":
        raise HTTPException(status_code=422, detail=result.detail)
    if result.status == "catalog_locked":
        raise HTTPException(status_code=409, detail=result.detail)
    raise HTTPException(status_code=500, detail=result.detail)


class _RequestIDMiddleware(BaseHTTPMiddleware):
    """Accept-or-mint ``X-Request-ID`` and bind it to the log context.

    The ID is stored on ``request.state`` and bound to the loguru context for
    the request lifetime, so every log record emitted while handling the
    request carries ``request_id``. Purely observational: it never gates
    behavior. The CORS allowlist is unchanged, so cross-origin browser
    callers cannot send or read the header yet.
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = (request.headers.get("X-Request-ID") or "").strip()
        if not request_id or len(request_id) > 128:
            request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        with logger.contextualize(request_id=request_id):
            response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


def create_app(  # noqa: C901
    database_manager: Optional[DatabaseManager] = None,
    *,
    sources_yaml_path: Optional[Path] = None,
) -> FastAPI:
    """Create a configured FastAPI application.

    `sources_yaml_path` exists so tests (and any future operator tooling)
    can point catalog mutations at an isolated file; production uses the
    real `news_collector/config/sources.yaml`.
    """

    _install_status_poll_access_filter()
    db_manager = database_manager or get_database_manager()
    collection_run_workflow = CollectionRunWorkflow(db_manager)
    publication_run_workflow = PublicationRunWorkflow(db_manager)
    source_catalog_workflow = SourceCatalogWorkflow(
        db_manager, sources_yaml_path=sources_yaml_path
    )

    @contextlib.asynccontextmanager
    async def _lifespan(_app: FastAPI):
        # Plan 060 / Phase 4a: restart recovery is deterministic, not
        # timer-dependent — the only process that could be holding a stale
        # "running" lease is the one that just (re)started, so this runs
        # once here rather than on a periodic schedule. This is the first
        # process-startup hook this codebase has needed at all (checked:
        # no `@app.on_event`/`lifespan` precedent exists anywhere in the
        # repo) — `lifespan` is the current, non-deprecated FastAPI
        # mechanism for it.
        recovered = collection_run_workflow.recover_expired_leases()
        if recovered:
            logger.warning(
                "Startup: recovered {} stale collection run(s): {}",
                len(recovered),
                recovered,
            )
        recovered_pub = publication_run_workflow.recover_expired_leases()
        if recovered_pub:
            logger.warning(
                "Startup: recovered {} stale publication run(s): {}",
                len(recovered_pub),
                recovered_pub,
            )
        publication_run_workflow.start_reconciler()
        autogen_stop = _start_image_autogen(publication_run_workflow)
        try:
            yield
        finally:
            if autogen_stop is not None:
                autogen_stop.set()
            publication_run_workflow.stop_reconciler()

    app = FastAPI(title="Noticiencias API", version="1.0.0", lifespan=_lifespan)

    # Phase 2: the Refinery admin GUI is a separate static app; allow its
    # origin(s) to call the admin surface cross-origin. Explicit allowlist
    # only — never "*" (Bearer auth in headers, no cookies). Defaults cover
    # `astro dev` (4321) and `astro preview` (4322).
    from fastapi.middleware.cors import CORSMiddleware

    cors_origins = [
        origin.strip()
        for origin in os.environ.get(
            "ADMIN_CORS_ORIGINS", "http://localhost:4321,http://localhost:4322"
        ).split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    # Correlation ID for every request (accept-or-mint, see the middleware).
    app.add_middleware(_RequestIDMiddleware)

    def get_params(
        source: Optional[List[str]] = Query(None, alias="source"),
        topic: Optional[List[str]] = Query(None, alias="topic"),
        date_from: Optional[Any] = Query(None, alias="date_from"),
        date_to: Optional[Any] = Query(None, alias="date_to"),
        page_size: int = Query(20, ge=1, le=50, alias="page_size"),
        cursor: Optional[str] = Query(None, alias="cursor"),
    ) -> ArticleListParams:
        try:
            return ArticleListParams(
                source=source,
                topic=topic,
                date_from=date_from,
                date_to=date_to,
                page_size=page_size,
                cursor=cursor,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def get_db() -> DatabaseManager:
        return db_manager

    @app.get("/healthz")
    def health_probe(manager: DatabaseManager = Depends(get_db)) -> Dict[str, Any]:
        status = manager.get_health_status()
        return {
            "status": "ok" if status.get("status") == "healthy" else "degraded",
            "details": status,
        }

    @app.get("/readyz")
    def readiness_probe(manager: DatabaseManager = Depends(get_db)) -> Dict[str, Any]:
        try:
            with manager.get_session() as session:
                session.query(func.count(Article.id)).scalar()
        except Exception as exc:  # pragma: no cover - defensive branch
            raise HTTPException(status_code=503, detail="database unavailable") from exc
        return {"status": "ready"}

    @app.get("/v1/articles", response_model=ArticlesEnvelope)
    def list_ranked_articles(
        params: ArticleListParams = Depends(get_params),
        manager: DatabaseManager = Depends(get_db),
    ) -> ArticlesEnvelope:
        score_column = func.coalesce(Article.final_score, 0.0)
        with manager.get_session() as session:
            latest_log_subquery = _latest_score_log_subquery(session)

            score_log_alias = aliased(ScoreLog)

            # Explicit projection (plan 045): select exactly the columns the
            # payload and cursor need instead of hydrating full Article and
            # ScoreLog ORM entities (which include heavy Text/JSON columns).
            query = (
                session.query(
                    Article.id.label("article_id"),
                    Article.title,
                    Article.summary,
                    Article.url,
                    Article.source_id,
                    Article.source_name,
                    Article.category,
                    Article.published_date,
                    Article.collected_date,
                    Article.final_score,
                    Article.score_components,
                    Article.article_metadata,
                    Article.keywords,
                    score_log_alias.id.label("score_log_id"),
                    score_log_alias.score_explanation,
                )
                .outerjoin(
                    latest_log_subquery,
                    latest_log_subquery.c.article_id == Article.id,
                )
                .outerjoin(
                    score_log_alias,
                    score_log_alias.id == latest_log_subquery.c.latest_id,
                )
                .filter(Article.processing_status == "completed")
            )

            if params.source:
                query = query.filter(Article.source_id.in_(params.source))

            if params.date_from:
                query = query.filter(Article.published_date >= params.date_from)

            if params.date_to:
                query = query.filter(Article.published_date <= params.date_to)

            query = _apply_topic_filters(query, params.topic or [])

            if params.cursor:
                cursor_score, cursor_collected, cursor_id = _decode_cursor(
                    params.cursor
                )
                query = query.filter(
                    or_(
                        score_column < cursor_score,
                        and_(
                            score_column == cursor_score,
                            Article.collected_date < cursor_collected,
                        ),
                        and_(
                            score_column == cursor_score,
                            Article.collected_date == cursor_collected,
                            Article.id < cursor_id,
                        ),
                    )
                )

            query = query.order_by(
                score_column.desc(),
                Article.collected_date.desc(),
                Article.id.desc(),
            )

            records: List[RowType] = query.limit(params.page_size + 1).all()

            has_more = len(records) > params.page_size
            if has_more:
                records = records[: params.page_size]

            payload = [_build_article_payload(row) for row in records]
            next_cursor = _encode_cursor(records[-1]) if has_more else None

            return ArticlesEnvelope(
                data=[ArticleResponse(**item) for item in payload],
                pagination=PaginationResponse(
                    next_cursor=next_cursor,
                    has_more=has_more,
                    page_size=params.page_size,
                    returned=len(payload),
                ),
                filters={
                    "source": params.source or [],
                    "topic": params.topic or [],
                    "date_from": (
                        params.date_from.isoformat() if params.date_from else None
                    ),
                    "date_to": params.date_to.isoformat() if params.date_to else None,
                },
                meta={"generated_at": datetime.now(timezone.utc).isoformat()},
            )

    @app.get(
        "/v1/articles/{article_id}/related",
        response_model=List[RelatedArticleResponse],
    )
    def get_related_articles(
        article_id: int,
        manager: DatabaseManager = Depends(get_db),
    ) -> List[RelatedArticleResponse]:
        with manager.get_session() as session:
            article = (
                session.query(Article.id, Article.cluster_id)
                .filter(Article.id == article_id)
                .first()
            )
            if article is None:
                raise HTTPException(status_code=404, detail="Article not found")
            if article.cluster_id is None:
                return []

            # Plan 148: select exactly the columns RelatedArticleResponse
            # serializes (same projection discipline as
            # ``_build_article_payload``), instead of hydrating full Article
            # rows — content/article_metadata are the large columns and are
            # never read here. Filter, ordering and limit stay byte-identical.
            related = (
                session.query(
                    Article.id,
                    Article.title,
                    Article.source_id,
                    Article.source_name,
                    Article.url,
                    Article.final_score,
                )
                .filter(
                    Article.cluster_id == article.cluster_id,
                    Article.id != article_id,
                )
                .order_by(
                    func.coalesce(Article.final_score, 0.0).desc(),
                    Article.id.desc(),
                )
                .limit(20)
                .all()
            )
            return [
                RelatedArticleResponse(
                    id=item.id,
                    title=item.title,
                    source=RelatedSourceResponse(
                        **project_source(item),
                    ),
                    url=item.url,
                    score=item.final_score,
                )
                for item in related
            ]

    webhook_router = APIRouter(
        route_class=bounded_body_route(
            verify_webhook_token,
            lambda: _WEBHOOK_MAX_BODY_BYTES,
            _webhook_payload_too_large,
            declared_first=True,
        )
    )

    @webhook_router.post(
        "/api/v1/webhook/frontend",
        status_code=status.HTTP_202_ACCEPTED,
    )
    def frontend_webhook(
        payload: Dict[str, Any],
        manager: DatabaseManager = Depends(get_db),
        _: Optional[str] = Header(None, alias="Authorization"),
    ) -> Dict[str, Any]:
        """Receive CI callbacks from the Noticiencias frontend.

        Accepts ``validation_result`` (Content Guard) and
        ``publish_complete`` (GitHub Pages deploy) events.

        The delivery is persisted as a durable receipt before processing
        (plan 060 Phase 5a); a duplicate delivery returns the stored result
        without reapplying transitions. The response is always 202 unless
        payload validation fails.
        """
        from news_collector.contracts.webhook import parse_webhook_payload
        from news_collector.serving.webhook_handler import handle_webhook_event

        # Validate payload structure
        try:
            event = parse_webhook_payload(payload)
        except Exception as exc:
            logger.warning("Invalid webhook payload: {}", exc)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid payload: {exc}",
            ) from exc

        # Receipt-first, idempotent handling: the handler never raises for a
        # processing failure — it records a failed receipt and still returns a
        # body — so the response stays 202 per the callback contract.
        return handle_webhook_event(event, manager)

    app.include_router(webhook_router)

    # ------------------------------------------------------------------
    # Admin surface (/v1/admin/*) — Phase 1 of the Refinery GUI decoupling.
    #
    # Read-oriented per LAW-B4 (serving may compose read-only queries against
    # storage). The two mutation endpoints only dispatch to existing,
    # idempotent storage transitions (mirroring the webhook handler pattern);
    # no editorial write workflow lives here (§3.6).
    # ------------------------------------------------------------------

    @app.get("/v1/admin/articles", response_model=AdminArticleListEnvelope)
    def admin_list_articles(
        status_filter: str = Query("pending", alias="status"),
        source: Optional[List[str]] = Query(None, alias="source"),
        page_size: int = Query(20, ge=1, le=50, alias="page_size"),
        cursor: Optional[str] = Query(None, alias="cursor"),
        include_unsourced: bool = Query(False, alias="include_unsourced"),
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminArticleListEnvelope:
        # "publishable" is a virtual filter, not a real processing_status: the
        # current export shortlist minus anything already in flight / deployed.
        # It is where an editor picks candidates for "Refine & publish" (the
        # bulk of them sit at processing_status='completed', not 'pending').
        publishable_only = status_filter == "publishable"
        if not publishable_only and status_filter not in _ADMIN_VALID_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Invalid status '{status_filter}'. "
                    f"Valid: {sorted(_ADMIN_VALID_STATUSES | {'publishable'})}"
                ),
            )

        export_scores = load_export_candidate_scores()
        score_column = func.coalesce(Article.final_score, 0.0)
        with manager.get_session() as session:
            latest_log_subquery = _latest_score_log_subquery(session)
            score_log_alias = aliased(ScoreLog)

            query = (
                session.query(
                    Article.id.label("article_id"),
                    Article.title,
                    Article.summary,
                    Article.url,
                    Article.source_id,
                    Article.source_name,
                    Article.category,
                    Article.published_date,
                    Article.collected_date,
                    Article.final_score,
                    Article.score_components,
                    Article.article_metadata,
                    Article.keywords,
                    Article.processing_status,
                    Article.error_message,
                    Article.published_url,
                    Article.published_at,
                    Article.doi,
                    score_log_alias.score_explanation,
                )
                .outerjoin(
                    latest_log_subquery,
                    latest_log_subquery.c.article_id == Article.id,
                )
                .outerjoin(
                    score_log_alias,
                    score_log_alias.id == latest_log_subquery.c.latest_id,
                )
            )

            if publishable_only:
                # in_(()) on an empty shortlist is a valid always-false filter
                # in SQLAlchemy 2.x — an empty export yields an empty page.
                query = query.filter(
                    Article.id.in_(tuple(export_scores)),
                    # Plan 205: `rejected` (final editorial decision or closed
                    # PR) never returns to the shortlist, even while an older
                    # export on disk still lists it.
                    Article.processing_status.notin_(("publishing", "rejected")),
                    Article.published_url.is_(None),
                    Article.published_at.is_(None),
                )
            else:
                query = query.filter(Article.processing_status == status_filter)

            if source:
                query = query.filter(Article.source_id.in_(source))

            # Plan 252: a study already published never reaches the candidate
            # list; the count keeps the hiding visible (as plan 241 does).
            coverage = _load_coverage_context(manager)
            hidden_already_covered = 0
            if publishable_only:
                covered_ids = _covered_shortlist_ids(session, export_scores, coverage)
                if covered_ids:
                    hidden_already_covered = query.filter(
                        Article.id.in_(covered_ids)
                    ).count()
                    query = query.filter(Article.id.notin_(covered_ids))

            # Plan 241: the publishable view hides shortlist items whose source
            # page links no primary source; the count keeps the hiding visible.
            hidden_without_primary = 0
            if publishable_only and not include_unsourced:
                blocks = Article.article_metadata[SCREEN_KEY]["blocks"].as_boolean()
                hidden_without_primary = query.filter(blocks.is_(True)).count()
                query = query.filter(or_(blocks.is_(None), blocks.is_(False)))

            if cursor:
                cursor_score, cursor_collected, cursor_id = _decode_cursor(cursor)
                query = query.filter(
                    or_(
                        score_column < cursor_score,
                        and_(
                            score_column == cursor_score,
                            Article.collected_date < cursor_collected,
                        ),
                        and_(
                            score_column == cursor_score,
                            Article.collected_date == cursor_collected,
                            Article.id < cursor_id,
                        ),
                    )
                )

            query = query.order_by(
                score_column.desc(),
                Article.collected_date.desc(),
                Article.id.desc(),
            )

            records: List[RowType] = query.limit(page_size + 1).all()
            has_more = len(records) > page_size
            if has_more:
                records = records[:page_size]

            items = [
                _build_admin_list_item(row, export_scores, coverage) for row in records
            ]
            next_cursor = _encode_cursor(records[-1]) if has_more else None
            _attach_similar_groups(items)

            return AdminArticleListEnvelope(
                data=items,
                pagination=AdminArticlePagination(
                    next_cursor=next_cursor,
                    has_more=has_more,
                    page_size=page_size,
                    returned=len(items),
                ),
                filters={
                    "status": status_filter,
                    "source": source or [],
                    "include_unsourced": include_unsourced,
                },
                meta={
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "hidden_without_primary_source": hidden_without_primary,
                    "hidden_already_covered": hidden_already_covered,
                },
            )

    @app.get(
        "/v1/admin/articles/{article_id}",
        response_model=AdminArticleDetail,
    )
    def admin_article_detail(
        article_id: int,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminArticleDetail:
        with manager.get_session() as session:
            latest_log_subquery = _latest_score_log_subquery(session)
            score_log_alias = aliased(ScoreLog)

            row = (
                session.query(
                    Article.id.label("article_id"),
                    Article.title,
                    Article.summary,
                    Article.url,
                    Article.source_id,
                    Article.source_name,
                    Article.category,
                    Article.published_date,
                    Article.collected_date,
                    Article.final_score,
                    Article.score_components,
                    Article.article_metadata,
                    Article.keywords,
                    Article.processing_status,
                    Article.error_message,
                    Article.published_url,
                    Article.published_at,
                    Article.doi,
                    Article.content,
                    Article.cluster_id,
                    score_log_alias.final_score.label("latest_score"),
                    score_log_alias.score_explanation.label("score_explanation"),
                )
                .outerjoin(
                    latest_log_subquery,
                    latest_log_subquery.c.article_id == Article.id,
                )
                .outerjoin(
                    score_log_alias,
                    score_log_alias.id == latest_log_subquery.c.latest_id,
                )
                .filter(Article.id == article_id)
                .first()
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Article not found")

            list_item = _build_admin_list_item(
                row, load_export_candidate_scores(), _load_coverage_context(manager)
            )
            metadata = dict(row.article_metadata or {})
            detail = list_item.model_dump()
            detail.update(
                {
                    "content": row.content,
                    "cluster_id": row.cluster_id,
                    "article_metadata": metadata,
                    "publication": metadata.get("publication") or {},
                    "audit": metadata.get("audit") or {},
                    "latest_score": row.latest_score,
                    "latest_score_explanation": row.score_explanation,
                }
            )
            return AdminArticleDetail(**detail)

    source_health_router = APIRouter(
        route_class=bounded_body_route(
            verify_source_health_ingest_token,
            lambda: SOURCE_HEALTH_MAX_BODY_BYTES,
            lambda _size, limit: HTTPException(
                status_code=413,
                detail=f"Source-health snapshot exceeds {limit} bytes",
            ),
        )
    )

    @source_health_router.put(
        "/v1/admin/sources/health",
        response_model=AdminSourceHealthIngestResult,
        responses={
            413: {"description": "Source-health snapshot body exceeds the 1 MiB limit."}
        },
    )
    def admin_ingest_source_health(
        snapshot: SourceHealthSnapshot,
        _: None = Depends(verify_source_health_ingest_token),
    ) -> AdminSourceHealthIngestResult:
        try:
            write_source_health_snapshot(_admin_source_health_path(), snapshot)
        except OSError as exc:
            logger.error("Failed to store source health snapshot: {}", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Source-health snapshot storage is unavailable",
            ) from exc
        return AdminSourceHealthIngestResult(
            generated_at=snapshot.generated_at,
            source_count=len(snapshot.sources),
        )

    app.include_router(source_health_router)

    @app.get("/v1/admin/sources/health", response_model=AdminSourceHealthEnvelope)
    def admin_source_health(
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminSourceHealthEnvelope:
        health_path = _admin_source_health_path()
        if not health_path.exists():
            return AdminSourceHealthEnvelope(status="missing")
        try:
            data = _cached_file_value(
                health_path,
                lambda: json.loads(health_path.read_text(encoding="utf-8")),
            )
            if not isinstance(data, dict):
                raise ValueError("source health export must be an object")
            raw_sources = data.get("sources")
            if raw_sources is None:
                raw_sources = {
                    key: value for key, value in data.items() if key != "generated_at"
                }
            records = _parse_source_health_records(raw_sources)
            snapshot_status, generated_at = _source_health_snapshot_freshness(
                data.get("generated_at"), records
            )
        except (OSError, ValueError, ValidationError) as exc:
            logger.warning("Failed to read source health export: {}", exc)
            return AdminSourceHealthEnvelope(status="invalid")
        try:
            circuits = manager.get_all_circuit_states()
        except Exception as exc:  # export stays useful without live state
            logger.warning("Failed to read circuit states: {}", exc)
            circuits = {}
        merged = [
            SourceHealthRecord.model_validate(
                _merge_circuit_into_health_record(
                    record.model_dump(mode="json"), circuits
                )
            )
            for record in records
        ]
        return AdminSourceHealthEnvelope(
            status=snapshot_status,
            generated_at=generated_at,
            sources=merged,
        )

    @app.get("/v1/admin/analytics", response_model=AdminAnalyticsEnvelope)
    def admin_analytics(
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminAnalyticsEnvelope:
        from news_collector.serving.analytics_read_model import (
            build_analytics_read_model,
        )

        model = build_analytics_read_model(manager)
        return AdminAnalyticsEnvelope(
            **model,
            as_of=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )

    @app.get("/v1/admin/config", response_model=AdminConfigSnapshot)
    def admin_config(
        _: None = Depends(verify_admin_token),
    ) -> AdminConfigSnapshot:
        cfg = _load_config_cached()
        github = {
            "user_name": cfg.github.user_name,
            "source_repo_url": cfg.github.source_repo_url,
            "target_repo_url": cfg.github.target_repo_url,
        }
        ollama = {
            "model": cfg.ollama.model,
            "translator_model": cfg.ollama.translator_model,
            "editor_model": cfg.ollama.editor_model,
            "headlines_model": cfg.ollama.headlines_model,
            "enrichment_model": cfg.ollama.enrichment_model,
        }
        weights_value: Any = cfg.scoring.weights
        if hasattr(weights_value, "model_dump"):
            weights_value = weights_value.model_dump(mode="python")
        scoring = {
            "weights": weights_value,
        }
        return AdminConfigSnapshot(
            environment=cfg.app.environment,
            debug=cfg.app.debug,
            timezone=cfg.app.timezone,
            github=github,
            ollama=ollama,
            scoring=scoring,
        )

    @app.post(
        "/v1/admin/articles/{article_id}/audit-status",
        response_model=AdminMutationResult,
    )
    def admin_audit_status(
        article_id: int,
        payload: AdminAuditStatusUpdate,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        ok = manager.update_article_audit_status(
            article_id, payload.audit_status, payload.reason
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Article not found")
        return AdminMutationResult(
            status="ok",
            detail=f"Audit status '{payload.audit_status}' recorded",
            updated=1,
        )

    @app.post(
        "/v1/admin/articles/{article_id}/reject",
        response_model=AdminMutationResult,
    )
    def admin_reject_article(
        article_id: int,
        payload: AdminRejectRequest,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        with manager.get_session() as session:
            article = session.query(Article).filter(Article.id == article_id).first()
            if article is None:
                raise HTTPException(status_code=404, detail="Article not found")
            metadata = article.article_metadata or {}
            refinery_id = (metadata.get("publication") or {}).get("refinery_id")
            if not refinery_id:
                return AdminMutationResult(
                    status="noop",
                    detail="Article has no named publication attempt to reject",
                )
        updated = manager.reject_publication_attempts(
            [str(refinery_id)], payload.reason
        )
        if updated == 0:
            return AdminMutationResult(
                status="noop",
                detail="Publication attempt already rejected or not in flight",
            )
        return AdminMutationResult(
            status="ok",
            detail=f"Rejected publication attempt {refinery_id}",
            updated=updated,
        )

    # ------------------------------------------------------------------
    # Phase 3/4a: operational surface (fetch/reprocess/manage)
    # ------------------------------------------------------------------
    # Plan 060 / Phase 4a: these two routes are now thin wrappers around
    # CollectionRunWorkflow (news_collector/logic/workflows/
    # collection_run_workflow.py) — request parsing, typed-result-to-HTTP-
    # status mapping, response mapping, nothing else. The `workflow_runs`
    # DB row is the only source of truth; no module-global run state.

    @app.get("/v1/admin/runs", response_model=AdminRunHistoryEnvelope)
    def admin_list_runs(
        run_type: Optional[AdminRunType] = Query(None, alias="run_type"),
        limit: int = Query(20, ge=1, le=50),
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminRunHistoryEnvelope:
        """List recent collection/publication runs from durable workflow rows."""
        query = select(WorkflowRun).where(
            WorkflowRun.run_type.in_(("collection", "publication"))
        )
        if run_type is not None:
            query = query.where(WorkflowRun.run_type == run_type)
        with manager.get_session() as session:
            rows = (
                session.execute(
                    query.order_by(
                        WorkflowRun.started_at.desc(), WorkflowRun.id.desc()
                    ).limit(limit)
                )
                .scalars()
                .all()
            )

        runs = [_run_history_item(row) for row in rows]
        return AdminRunHistoryEnvelope(
            runs=runs,
            generated_at=datetime.now(timezone.utc).isoformat(),
            limit=limit,
        )

    @app.post(
        "/v1/admin/collect",
        response_model=AdminCollectStarted,
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            409: {
                "model": AdminCollectStarted,
                "description": "A collection run is already queued or running.",
            }
        },
    )
    def admin_collect(
        payload: AdminCollectRequest,
        response: Response,
        _: None = Depends(verify_admin_token),
    ) -> AdminCollectStarted:
        """Start a collection cycle (async). Dry-run simulates without
        persisting — used by the GUI's fetch-news action and its dry-run
        toggle. Two concurrent calls yield exactly one 202 (started) and
        one 409 (already_running, carrying the existing run's id)."""
        result = collection_run_workflow.start(dry_run=payload.dry_run)
        if result.status == "already_running":
            response.status_code = status.HTTP_409_CONFLICT
            return AdminCollectStarted(
                run_id=str(result.run_id),
                status="running",
                detail=result.detail,
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return AdminCollectStarted(
            run_id=str(result.run_id),
            status="queued",
            detail=(
                "Collection started (dry-run)"
                if payload.dry_run
                else "Collection started"
            ),
        )

    @app.get(
        "/v1/admin/collect/status",
        response_model=AdminCollectStatus,
        responses={
            404: {
                "model": AdminCollectStatus,
                "description": "run_id was given but does not match any run.",
            }
        },
    )
    def admin_collect_status(
        response: Response,
        run_id: Optional[str] = Query(None, alias="run_id"),
        _: None = Depends(verify_admin_token),
    ) -> AdminCollectStatus:
        """Return the most recent collection run (or the named one via
        ?run_id=). An unrecognized run_id returns 404 — it never falls
        back to the latest run."""
        parsed_run_id: Optional[int] = None
        if run_id is not None:
            try:
                parsed_run_id = int(run_id)
            except ValueError:
                parsed_run_id = None
                if run_id:
                    # Non-numeric run_id can never match a workflow_runs.id
                    # — same "unrecognized id" outcome as a numeric id that
                    # doesn't exist, not a 422 (the caller just gets a 404).
                    response.status_code = status.HTTP_404_NOT_FOUND
                    return AdminCollectStatus()

        result = collection_run_workflow.get_status(parsed_run_id)
        if result.status == "not_found":
            if parsed_run_id is not None:
                response.status_code = status.HTTP_404_NOT_FOUND
            return AdminCollectStatus()

        # Invariant: get_status() only sets status="found" alongside a
        # populated run_status (see CollectionRunStatusResult), and its
        # collection lifecycle only uses AdminRunStatus members. Publication's
        # waiting_for_image state does not widen the collection contract.
        active = result.run_status in ("queued", "running")
        return AdminCollectStatus(
            run_id=str(result.run_id),
            status=cast(AdminRunStatus, result.run_status),
            started_at=result.started_at.isoformat() if result.started_at else None,
            finished_at=result.finished_at.isoformat() if result.finished_at else None,
            error=result.error_detail,
            summary=result.summary,
            active=active,
            progress=(
                AdminRunProgress.model_validate(result.progress)
                if result.progress and result.run_status in ("queued", "running")
                else None
            ),
            heartbeat_at=(
                result.heartbeat_at.isoformat() if result.heartbeat_at else None
            ),
            progress_events=result.progress_events,
            events_truncated=result.events_truncated,
        )

    # ------------------------------------------------------------------
    # Phase 4c: publication ("Refine & Publish") — thin wrapper around
    # PublicationRunWorkflow, exactly like the collect routes above.
    # ------------------------------------------------------------------

    @app.post(
        "/v1/admin/publish",
        response_model=AdminPublishStarted,
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            409: {
                "model": AdminPublishStarted,
                "description": (
                    "A publication run is already queued or running "
                    "(the body carries its run id)."
                ),
            }
        },
    )
    def admin_publish(
        payload: AdminPublishRequest,
        response: Response,
        _: None = Depends(verify_admin_token),
    ) -> AdminPublishStarted:
        """Start one Refinery run (async): refine a candidate article (by
        `article_id`, must be in the current export) or ingest+refine a
        `article_url`, then open a PR against the frontend repo. Exactly one
        of `article_id` / `article_url` is required. A second call while one
        run is active yields 409 with the active run's id. Missing images
        defer publication after the editorial work is durably saved."""
        if payload.article_url is not None:
            _validate_publish_article_url(payload.article_url)
        result = publication_run_workflow.start(
            article_id=payload.article_id,
            article_url=payload.article_url,
        )
        if result.status == "invalid_request":
            raise HTTPException(status_code=422, detail=result.detail)
        if result.status == "already_running":
            response.status_code = status.HTTP_409_CONFLICT
            return AdminPublishStarted(
                run_id=str(result.run_id), status="running", detail=result.detail
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return AdminPublishStarted(
            run_id=str(result.run_id),
            status=(
                "waiting_for_image"
                if result.status == "waiting_for_image"
                else "succeeded" if result.status == "existing" else "queued"
            ),
            detail=result.detail,
        )

    @app.get(
        "/v1/admin/publish/status",
        response_model=AdminPublishStatus,
        responses={
            404: {
                "model": AdminPublishStatus,
                "description": "run_id was given but does not match any run.",
            }
        },
    )
    def admin_publish_status(
        response: Response,
        run_id: Optional[str] = Query(None, alias="run_id"),
        _: None = Depends(verify_admin_token),
    ) -> AdminPublishStatus:
        """Most recent publication run, or the named one via ?run_id=. An
        unrecognized run_id returns 404 — never falls back to the latest."""
        parsed_run_id: Optional[int] = None
        if run_id is not None:
            try:
                parsed_run_id = int(run_id)
            except ValueError:
                if run_id:
                    response.status_code = status.HTTP_404_NOT_FOUND
                    return AdminPublishStatus()

        result = publication_run_workflow.get_status(parsed_run_id)
        if result.status == "not_found":
            if parsed_run_id is not None:
                response.status_code = status.HTTP_404_NOT_FOUND
            return AdminPublishStatus()

        summary = result.summary if isinstance(result.summary, dict) else {}
        waiting = result.run_status == "waiting_for_image"
        return AdminPublishStatus(
            run_id=str(result.run_id),
            status=cast(AdminPublicationRunStatus, result.run_status),
            started_at=result.started_at.isoformat() if result.started_at else None,
            finished_at=result.finished_at.isoformat() if result.finished_at else None,
            error=result.error_detail,
            summary=summary,
            active=result.run_status in ("queued", "running"),
            pr_url=summary.get("pr_url"),
            failure_class=summary.get("failure_class"),
            final_slug=summary.get("final_slug"),
            editorial_completed_count=summary.get("editorial_completed_count", 0),
            waiting_for_image_count=summary.get("waiting_for_image_count", 0),
            image_brief_slug=summary.get("image_brief_slug"),
            image_reason=summary.get("image_reason"),
            progress=(
                AdminPublishProgress.model_validate(result.progress)
                if result.progress
                and result.run_status in ("queued", "running")
                and not waiting
                else None
            ),
            heartbeat_at=(
                result.heartbeat_at.isoformat()
                if result.heartbeat_at and not waiting
                else None
            ),
            typical_seconds=result.typical_seconds if not waiting else None,
            progress_events=result.progress_events,
            events_truncated=result.events_truncated,
        )

    @app.post(
        "/v1/admin/publish/batch",
        response_model=AdminPublishBatchStarted,
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            409: {
                "model": AdminPublishBatchStarted,
                "description": "A publication run is already queued or running.",
            }
        },
    )
    def admin_publish_batch(
        payload: AdminPublishBatchRequest,
        response: Response,
        _: None = Depends(verify_admin_token),
    ) -> AdminPublishBatchStarted:
        """Start one batch Refinery run (async) for 1..5 article ids: each id
        is refined sequentially in a single run/slot and gets an explicit
        per-item outcome in the run summary (poll the existing
        `/v1/admin/publish/status` endpoint — batch rows share it). Empty,
        oversized, duplicate, or non-positive id lists yield 422. A second
        call while any run is active yields 409 with the active run's id."""
        result = publication_run_workflow.start_batch(
            article_ids=list(payload.article_ids),
        )
        if result.status == "invalid_request":
            raise HTTPException(status_code=422, detail=result.detail)
        if result.status == "already_running":
            response.status_code = status.HTTP_409_CONFLICT
            return AdminPublishBatchStarted(
                run_id=str(result.run_id),
                status="running",
                detail=result.detail,
                accepted_ids=[],
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return AdminPublishBatchStarted(
            run_id=str(result.run_id),
            status=(
                "waiting_for_image"
                if result.status == "waiting_for_image"
                else "succeeded" if result.status == "existing" else "queued"
            ),
            detail=result.detail,
            accepted_ids=list(payload.article_ids),
        )

    @app.get("/v1/admin/quality/recent", response_model=AdminQualityRecentEnvelope)
    def admin_quality_recent(
        limit: int = Query(20, ge=1, le=50, alias="limit"),
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminQualityRecentEnvelope:
        """Most recent publication runs with their persisted quality signals
        (plan 066 review loop): outcome (PR link / failure) plus the
        `readability` stage and the full stage checklist. Runs predating a
        signal (or interrupted before writing one) show nulls — never 500."""
        with manager.get_session() as session:
            rows = (
                session.query(WorkflowRun)
                .filter(WorkflowRun.run_type == "publication")
                .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id.desc())
                .limit(limit)
                .all()
            )
            items = [_build_quality_run_item(row) for row in rows]
            numeric_ids: List[int] = []
            for item in items:
                if item.article_id is not None:
                    with contextlib.suppress(ValueError, TypeError):
                        numeric_ids.append(int(item.article_id))
            audit_by_article, audit_states_unavailable = _quality_audit_states(
                session, numeric_ids
            )
        for item in items:
            if item.article_id is not None:
                with contextlib.suppress(ValueError, TypeError):
                    item.audit_state = audit_by_article.get(int(item.article_id))

        suits = [
            item.readability.suitability
            for item in items
            if item.readability is not None and item.readability.suitability is not None
        ]
        meta: Dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        if audit_states_unavailable:
            meta["audit_states_unavailable"] = True
        return AdminQualityRecentEnvelope(
            runs=items,
            aggregate=AdminQualityAggregate(
                count=len(items),
                succeeded=sum(1 for item in items if item.status == "succeeded"),
                failed=sum(1 for item in items if item.status == "failed"),
                with_readability=sum(
                    1 for item in items if item.readability is not None
                ),
                avg_suitability=round(sum(suits) / len(suits), 3) if suits else None,
            ),
            meta=meta,
        )

    @app.get(
        "/v1/admin/dashboard/health",
        response_model=AdminDashboardHealthEnvelope,
    )
    def admin_dashboard_health(
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminDashboardHealthEnvelope:
        """Backend evidence for the dashboard health list (plan 060 Phase
        5c): publication attempts, callback receipts, and Content Guard
        outcomes, with an explicit ``evidence="none"`` (and ``status=
        "unknown"``) whenever no record exists to judge from — a zero-row
        query is never reported as ``pass``. Read-only."""
        return build_dashboard_health(manager)

    @app.get(
        "/v1/admin/webhook/receipts",
        response_model=AdminWebhookReceiptEnvelope,
    )
    def admin_webhook_receipts(
        after_id: Optional[int] = Query(None, ge=0),
        limit: int = Query(200, ge=1, le=1000),
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminWebhookReceiptEnvelope:
        """Durable frontend callbacks held by this serving instance (ADR-0011).

        Read-only inbox for a consumer with its own database (the local
        system of record): every status is returned because the sender's
        processing outcome says nothing about the consumer's state. Order is
        ``id`` ascending; ``after_id`` pages forward.
        """
        rows = manager.webhook_receipts.list_receipts(after_id=after_id, limit=limit)
        receipts = [
            AdminWebhookReceipt(
                id=row.id,
                delivery_key=row.delivery_key,
                event_type=row.event_type,
                status=row.status,
                attempts=row.attempts,
                payload=row.payload,
                received_at=row.received_at,
                processed_at=row.processed_at,
            )
            for row in rows
        ]
        return AdminWebhookReceiptEnvelope(
            receipts=receipts,
            meta={
                "count": len(receipts),
                "latest_id": receipts[-1].id if receipts else None,
            },
        )

    @app.post(
        "/v1/admin/articles/{article_id}/reprocess",
        response_model=AdminMutationResult,
    )
    def admin_reprocess_article(
        article_id: int,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        ok = manager.reset_article_for_reprocess(article_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Article not found")
        return AdminMutationResult(
            status="ok",
            detail=f"Article {article_id} reset to pending",
            updated=1,
        )

    @app.get("/v1/admin/sources", response_model=AdminSourceListEnvelope)
    def admin_list_sources(
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminSourceListEnvelope:
        # Phase 4b: one fresh catalog read + one batched circuit-state query
        # (plan 110 already replaced the old per-source loop). Plan 148
        # memoizes that read by sources.yaml mtime+size, so operator saves are
        # still visible on the next GET.
        catalog = _cached_file_value(
            source_catalog_workflow.sources_yaml_path,
            source_catalog_workflow.load,
        )

        circuits = manager.get_all_circuit_states()
        items: List[AdminSourceListItem] = []
        for source_id in sorted(catalog):
            config = catalog[source_id] or {}
            circuit = circuits.get(source_id)
            items.append(
                AdminSourceListItem(
                    source_id=source_id,
                    name=config.get("name"),
                    url=config.get("url"),
                    category=config.get("category"),
                    content_mode=config.get("content_mode"),
                    enrichment_strategy=config.get("enrichment_strategy"),
                    is_active=bool(circuit is None or circuit.get("is_active", True)),
                    circuit=circuit,
                )
            )
        return AdminSourceListEnvelope(sources=items)

    @app.post(
        "/v1/admin/sources/{source_id}/toggle",
        response_model=AdminMutationResult,
    )
    def admin_toggle_source(
        source_id: str,
        payload: AdminSourceToggleRequest,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        # DB-only mutation: active/circuit state lives in SQLite, never in
        # sources.yaml, so it does not go through SourceCatalogWorkflow.
        ok = manager.set_source_active(source_id, payload.active)
        if not ok:
            raise HTTPException(status_code=404, detail="Source not found")
        return AdminMutationResult(
            status="ok",
            detail=f"Source {source_id} {'activated' if payload.active else 'deactivated'}",
            updated=1,
        )

    @app.post(
        "/v1/admin/sources/{source_id}/reset",
        response_model=AdminMutationResult,
    )
    def admin_reset_source_circuit(
        source_id: str,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        # DB-only mutation: see admin_toggle_source.
        state = manager.get_source_circuit_state(source_id)
        if state is None:
            raise HTTPException(status_code=404, detail="Source not found")
        manager.update_source_circuit_state(source_id, success=True)
        return AdminMutationResult(
            status="ok",
            detail=f"Source {source_id} circuit reset to ACTIVE",
            updated=1,
        )

    @app.post("/v1/admin/config", response_model=AdminConfigSnapshot)
    def admin_save_config(
        payload: Dict[str, Any],
        _: None = Depends(verify_admin_token),
    ) -> AdminConfigSnapshot:
        """Validate and persist config.toml — same contract as the Streamlit
        app's save_toml_config (plan 033).

        The payload may be either (a) a PARTIAL patch (any section dicts)
        or (b) the sanitized snapshot returned by GET /v1/admin/config
        (top-level environment/debug/timezone, plus section dicts that may
        carry None values for optional fields). Both shapes are normalized
        into the full Config shape before schema + business-rule
        validation, then written atomically. Secrets are never accepted.
        """
        from noticiencias.config_manager import Config as _Config
        from noticiencias.config_manager import save_config as _save_config

        normalized = _normalize_config_payload(payload)

        # Merge over the current full config (deep) so partial patches
        # validate against the complete shape.
        current = load_config()
        merged = current.model_dump(mode="python")
        for section, values in normalized.items():
            if isinstance(values, dict) and isinstance(merged.get(section), dict):
                merged[section] = {**merged[section], **values}
            else:
                merged[section] = values

        try:
            validated = _Config.model_validate(merged)
            config_settings.validate_config(validated)
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Config rejected: {exc}"
            ) from exc

        validated._metadata = current._metadata
        _save_config(validated)
        snapshot = config_settings.refresh_runtime_config(validated)

        return AdminConfigSnapshot(
            environment=validated.app.environment,
            debug=validated.app.debug,
            timezone=validated.app.timezone,
            github={
                "user_name": validated.github.user_name,
                "source_repo_url": validated.github.source_repo_url,
                "target_repo_url": validated.github.target_repo_url,
            },
            ollama={
                "model": validated.ollama.model,
                "translator_model": validated.ollama.translator_model,
                "editor_model": validated.ollama.editor_model,
                "headlines_model": validated.ollama.headlines_model,
                "enrichment_model": validated.ollama.enrichment_model,
            },
            scoring={"weights": validated.scoring.weights.model_dump(mode="python")},
            meta={
                "version": snapshot.version,
                "changed_keys": sorted(snapshot.changed_keys),
                "restart_required_keys": sorted(snapshot.restart_required_keys),
            },
        )

    @app.get("/v1/admin/prompts", response_model=AdminPromptsEnvelope)
    def admin_get_prompts(
        _: None = Depends(verify_admin_token),
    ) -> AdminPromptsEnvelope:
        import yaml

        prompts_path = Path("config/prompts.yaml")
        if not prompts_path.exists():
            return AdminPromptsEnvelope(prompts={})
        try:
            data = _cached_file_value(
                prompts_path,
                lambda: yaml.safe_load(prompts_path.read_text(encoding="utf-8")) or {},
            )
        except (OSError, yaml.YAMLError) as exc:
            raise HTTPException(
                status_code=500, detail=f"Failed to read prompts: {exc}"
            ) from exc
        return AdminPromptsEnvelope(
            prompts={k: v for k, v in data.items() if isinstance(v, dict)}
        )

    @app.post("/v1/admin/prompts", response_model=AdminPromptsEnvelope)
    def admin_save_prompts(
        payload: AdminPromptsEnvelope,
        _: None = Depends(verify_admin_token),
    ) -> AdminPromptsEnvelope:
        import tempfile

        import yaml

        # Plan 123: bound the write surface (size cap + dict-shape check)
        # before touching disk.
        _validate_prompts_payload(payload.prompts)

        prompts_path = Path("config/prompts.yaml")
        prompts_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Atomic write: never leave a truncated prompts.yaml on crash.
            serialized = yaml.safe_dump(
                payload.prompts,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            )
            fd, tmp_name = tempfile.mkstemp(
                prefix=".prompts-", dir=str(prompts_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(serialized)
                os.replace(tmp_name, prompts_path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise
        except (OSError, yaml.YAMLError) as exc:
            raise HTTPException(
                status_code=500, detail=f"Failed to write prompts: {exc}"
            ) from exc
        return payload

    @app.get("/v1/admin/content", response_model=AdminContentEnvelope)
    def admin_published_content(
        _: None = Depends(verify_admin_token),
    ) -> Union[AdminContentEnvelope, JSONResponse]:
        cfg = load_config()
        missing = _published_content_missing_requirement(
            target_repo_url=str(cfg.github.target_repo_url or ""),
            collector_repo_root=Path(".").resolve(),
            temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
        )
        if missing is not None:
            return _published_content_unavailable_response(missing)
        try:
            from news_collector.logic.workflows.published_content import (
                resolve_published_content_snapshot,
            )
        except ImportError:
            # Defence in depth: a missing binary must never surface as a 500.
            return _published_content_unavailable_response("a working git installation")

        try:
            snapshot = resolve_published_content_snapshot(
                target_repo_url=cfg.github.target_repo_url,
                collector_repo_root=Path(".").resolve(),
                temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
                github_token=str(cfg.github.token or ""),
                refresh_clone=False,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"Content snapshot failed: {exc}"
            ) from exc
        return AdminContentEnvelope(
            source_label=snapshot.source_label,
            freshness_label=snapshot.freshness_label,
            articles=[
                {
                    "file_name": article.file_name,
                    "title": article.title,
                    "refinery_id": article.refinery_id,
                    "modified_at": article.modified_at.isoformat(),
                }
                for article in snapshot.articles
            ],
        )

    # Plan 177: the image-brief routes live in their own bounded router.
    app.include_router(
        build_router(
            verify_admin_token,
            on_image_ready=publication_run_workflow.reconcile_waiting,
            data_dir=publication_run_workflow.data_dir,
        )
    )

    # Plan 187: reader-report triage/decision routes live in their own
    # bounded router (same mounted-router idiom); mutations dispatch to
    # the pure transition rules + the report-decision repository, so no
    # editorial write policy lives in this adapter (LAW-B4).
    app.include_router(build_reader_report_router(verify_admin_token, get_db))

    @app.delete(
        "/v1/admin/content/{refinery_id}",
        response_model=AdminMutationResult,
    )
    def admin_unpublish_article(
        refinery_id: str,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> Union[AdminMutationResult, JSONResponse]:
        """Unpublish one article: git rm + commit + push + DB delete.

        Dispatches to reset_one_article (plan 017 semantics: DB rows are
        deleted only after the git push succeeds).
        """
        cfg = load_config()
        missing = _published_content_missing_requirement(
            target_repo_url=str(cfg.github.target_repo_url or ""),
            collector_repo_root=Path(".").resolve(),
            temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
        )
        if missing is not None:
            return _published_content_unavailable_response(missing)
        try:
            from news_collector.logic.workflows.published_content import (
                find_published_article_by_refinery_id,
                reset_one_article,
                resolve_published_content_snapshot,
            )
        except ImportError:
            # Defence in depth: a missing binary must never surface as a 500.
            return _published_content_unavailable_response("a working git installation")

        try:
            snapshot = resolve_published_content_snapshot(
                target_repo_url=cfg.github.target_repo_url,
                collector_repo_root=Path(".").resolve(),
                temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
                github_token=str(cfg.github.token or ""),
                refresh_clone=True,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"Content snapshot failed: {exc}"
            ) from exc

        article = find_published_article_by_refinery_id(snapshot.posts_dir, refinery_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Published article not found")

        try:
            db_row_deleted = reset_one_article(snapshot.repo_root, article, manager)
        except Exception as exc:
            logger.error("Unpublish failed for {}: {}", refinery_id, exc)
            raise HTTPException(
                status_code=500, detail=f"Unpublish failed: {exc}"
            ) from exc
        detail = f"Unpublished {refinery_id}"
        if not db_row_deleted:
            detail += "; its database row was kept (it has publication history)"
        return AdminMutationResult(status="ok", detail=detail, updated=1)

    @app.post(
        "/v1/admin/content/bulk-reset",
        response_model=AdminBulkResetResult,
    )
    def admin_bulk_reset_content(
        payload: AdminBulkResetRequest,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> Union[AdminBulkResetResult, JSONResponse]:
        """Bulk unpublish (batch_cap 5, continue-on-error, per-item report)."""
        cfg = load_config()
        missing = _published_content_missing_requirement(
            target_repo_url=str(cfg.github.target_repo_url or ""),
            collector_repo_root=Path(".").resolve(),
            temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
        )
        if missing is not None:
            return _published_content_unavailable_response(missing)
        try:
            from news_collector.logic.workflows.published_content import (
                find_published_article_by_refinery_id,
                reset_one_article,
                resolve_published_content_snapshot,
            )
        except ImportError:
            # Defence in depth: a missing binary must never surface as a 500.
            return _published_content_unavailable_response("a working git installation")
        from news_collector.serving.bulk_helper import run_bulk

        try:
            snapshot = resolve_published_content_snapshot(
                target_repo_url=cfg.github.target_repo_url,
                collector_repo_root=Path(".").resolve(),
                temp_target_dir=_PUBLISHED_CONTENT_TEMP_TARGET_DIR,
                github_token=str(cfg.github.token or ""),
                refresh_clone=True,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"Content snapshot failed: {exc}"
            ) from exc

        def _reset_one(refinery_id: str) -> None:
            article = find_published_article_by_refinery_id(
                snapshot.posts_dir, refinery_id
            )
            if article is None:
                raise FileNotFoundError(f"No published article for {refinery_id}")
            reset_one_article(snapshot.repo_root, article, manager)

        result = run_bulk(
            items=payload.refinery_ids,
            action=_reset_one,
            batch_cap=5,
        )
        return AdminBulkResetResult(
            succeeded=[str(item) for item in result.succeeded],
            failed=[
                AdminBulkResetFailure(
                    refinery_id=str(item) if item else "",
                    error=error,
                )
                for item, error in [
                    (f.item, f.error) for f in result.failed if f.item is not None
                ]
            ],
            summary=result.summary,
            not_processed=[str(item) for item in result.truncated],
            cap_note=next((f.error for f in result.failed if f.item is None), None),
        )

    @app.delete(
        "/v1/admin/sources/{source_id}",
        response_model=AdminMutationResult,
    )
    def admin_delete_source(
        source_id: str,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        """Delete a source: remove from sources.yaml AND drop the DB row.

        The catalog mutation goes through SourceCatalogWorkflow (advisory
        lock, atomic write, DB compensation — Phase 4b); the DB row is
        dropped inside the same locked section.
        """

        def _apply(catalog: Dict[str, Any]) -> Dict[str, Any]:
            if source_id not in catalog:
                raise SourceCatalogMutationRejected("Source not found")
            return {key: value for key, value in catalog.items() if key != source_id}

        def _sync(_catalog: Dict[str, Any]) -> None:
            if not manager.delete_source(source_id):
                logger.warning(
                    "Source {} removed from yaml but had no DB row.", source_id
                )

        result = source_catalog_workflow.mutate(_apply, db_sync_fn=_sync)
        _raise_for_source_catalog_result(result)
        return AdminMutationResult(
            status="ok",
            detail=f"Source {source_id} deleted",
            updated=1,
        )

    @app.post("/v1/admin/sources", response_model=AdminMutationResult)
    def admin_upsert_source(
        payload: AdminSourceUpsert,
        manager: DatabaseManager = Depends(get_db),
        _: None = Depends(verify_admin_token),
    ) -> AdminMutationResult:
        """Add or update a source (mirrors the old GUI's source editor).

        Merge semantics on update: start from the existing entry and overlay
        only the provided fields, so blacklist/etag/etag-metadata survive.
        On create, seed the old GUI's defaults plus the fields the catalog
        validator requires (tier/fetchability/interval — conservative
        defaults mirroring `manual_ingest`'s programmatic creation, since a
        catalog entry without them would fail the pipeline's own startup
        validation). The write goes through SourceCatalogWorkflow, then the
        DB row is upserted for circuit state.
        """
        outcome: Dict[str, bool] = {}

        def _apply(catalog: Dict[str, Any]) -> Dict[str, Any]:
            was_present = payload.source_id in catalog
            outcome["created"] = not was_present
            new_entry = dict(catalog.get(payload.source_id, {}))
            new_entry.update(
                {
                    "name": payload.name,
                    "url": payload.url,
                    "credibility_score": payload.credibility_score,
                    "category": payload.category,
                    "update_frequency": payload.update_frequency,
                    "_group": payload.group,
                }
            )
            if not was_present:
                new_entry.setdefault("language", "en")
                new_entry.setdefault("description", "Added via UI")
                new_entry.setdefault("typical_delay", 0)
                new_entry.setdefault("tier", "D")
                new_entry.setdefault("fetchability_score", 50)
                new_entry.setdefault("crawl_interval_seconds", 86400)
                new_entry.setdefault("enrichment_strategy", "http")

            updated = dict(catalog)
            updated[payload.source_id] = new_entry
            return updated

        def _sync(catalog: Dict[str, Any]) -> None:
            manager.upsert_source(payload.source_id, catalog[payload.source_id])

        result = source_catalog_workflow.mutate(_apply, db_sync_fn=_sync)
        _raise_for_source_catalog_result(result)

        created = outcome.get("created", False)
        return AdminMutationResult(
            status="ok",
            detail=(
                f"Source {payload.source_id} created"
                if created
                else f"Source {payload.source_id} updated"
            ),
            updated=1,
        )

    return app


__all__ = ["create_app"]

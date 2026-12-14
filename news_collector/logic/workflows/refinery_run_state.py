"""Per-article publication run state and identity helpers for RefineryEngine.

Extracted from ``news_collector/logic/workflows/refinery_engine.py`` (Wave 3
SOLID split) so mutable attempt state, article identity resolution, and
Pydantic error summaries live cleanly outside the main workflow orchestrator.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict

from news_collector.contracts import PublicationAttemptStageResult
from news_collector.contracts.publication_validation import PublicationFailureClass
from news_collector.logic.workflows.target_repo_writer import PendingImageAsset
from news_collector.utils.logger import get_logger

if TYPE_CHECKING:
    from news_collector.logic.workflows.refinery_engine import RefineryEngine

logger = get_logger().create_module_logger(__name__)


def _validation_error_fields(exc: Exception) -> str:
    """Field names of a pydantic ValidationError; the exception type otherwise."""
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return type(exc).__name__
    try:
        locations = {
            ".".join(str(part) for part in error.get("loc", ())) for error in errors()
        }
    except Exception:  # noqa: BLE001 - diagnostics must never mask the rejection
        return type(exc).__name__
    return ", ".join(sorted(loc for loc in locations if loc)) or type(exc).__name__


class _PublicationRun:
    """Mutable per-article publication state for one ``process_single_article`` call."""

    def __init__(self, engine: "RefineryEngine", article_id: str) -> None:
        self._engine = engine
        self.article_id = article_id
        self.stages: list[PublicationAttemptStageResult] = []
        self.numeric_id: int | None = None
        self.branch_name: str | None = None
        self.final_slug: str | None = None
        self.output_filename: str | None = None
        self.pr_url: str | None = None
        self.validation_summary_path: str | None = None
        self.pending_image_asset: PendingImageAsset | None = None

    def record_stage(self, name: str, success: bool, **details: Any) -> None:
        self.stages.append(
            PublicationAttemptStageResult(
                name=name,
                success=success,
                details={
                    key: value for key, value in details.items() if value is not None
                },
            )
        )
        self._engine._last_publication_stages = self.stages
        self._engine._notify_stage(self.article_id, name, success)

    def persist_attempt(
        self, success: bool, failure_class: PublicationFailureClass | None = None
    ) -> None:
        self._engine._persist_publication_attempt_summary(
            article_id=self.article_id,
            success=success,
            stages=self.stages,
            output_filename=self.output_filename,
            final_slug=self.final_slug,
            branch_name=self.branch_name,
            pr_url=self.pr_url,
            validation_summary_path=self.validation_summary_path,
            failure_class=failure_class,
            target_repo=getattr(
                getattr(self._engine.config, "github", None), "target_repo_url", None
            ),
        )


def _resolve_article_identity(article: Dict[str, Any]) -> str:
    """Return the stable identity string used as this article's refinery_id."""
    article_pk = article.get("id")
    if article_pk not in (None, ""):
        return str(article_pk)
    logger.warning(
        "Article has no DB id; falling back to title for refinery_id "
        f"(title={article.get('title')!r}). This article won't correlate "
        "reliably with frontend publication callbacks."
    )
    return str(article.get("title", "unknown"))

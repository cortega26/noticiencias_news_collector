"""Atomic checkpoint and parked-run storage for publication workflows."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING

from pydantic import TypeAdapter
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from news_collector.contracts.publication_checkpoint import (
    PublicationCheckpoint,
    PublicationItemOutcome,
)
from news_collector.storage.models import Article, WorkflowRun
from news_collector.utils.logger import get_logger

if TYPE_CHECKING:
    from news_collector.storage.database import DatabaseManager


logger = get_logger().create_module_logger(__name__)
_CHECKPOINTS = TypeAdapter(dict[str, PublicationCheckpoint])
_OUTCOMES = TypeAdapter(dict[str, PublicationItemOutcome])
#: Runs that still own (or already produced) a publication for an article.
_LIVE_OR_DONE = ("queued", "running", "waiting_for_image", "succeeded")


@dataclass(frozen=True)
class StrandedWaitDecision:
    """Whether a failed run's sealed image-wait draft may be resumed (plan 239)."""

    run_id: int
    article_ids: tuple[str, ...]
    eligible: bool
    reason: str
    previous_error_code: str | None = None


def _requested_article_ids(metadata: dict) -> set[str]:
    ids = {str(i) for i in metadata.get("article_ids") or []}
    if metadata.get("article_id") is not None:
        ids.add(str(metadata["article_id"]))
    return ids | set(metadata.get("checkpoints") or {})


class PublicationCheckpointRepository:
    """Own JSON checkpoint writes; workflow code never writes draft data directly."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def load(self, run_id: int, article_id: str) -> PublicationCheckpoint | None:
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            value = (
                (row.run_metadata or {}).get("checkpoints", {}).get(str(article_id))
                if row
                else None
            )
        return PublicationCheckpoint.model_validate(value) if value else None

    def save(self, run_id: int, checkpoint: PublicationCheckpoint) -> None:
        self._save_item(
            run_id,
            "checkpoints",
            checkpoint.article_id,
            checkpoint.model_dump(mode="json"),
        )

    def save_outcome(self, run_id: int, outcome: PublicationItemOutcome) -> None:
        """Persist rejected siblings too, even if they never produced a draft."""
        self._save_item(
            run_id, "item_outcomes", outcome.article_id, outcome.model_dump(mode="json")
        )

    def outcomes(self, run_id: int) -> dict[str, PublicationItemOutcome]:
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            values = (row.run_metadata or {}).get("item_outcomes", {}) if row else {}
        return _OUTCOMES.validate_python(values)

    def _save_item(
        self, run_id: int, section: str, article_id: str, value: dict
    ) -> None:
        # The publication worker is single-flight; heartbeat writes touch only
        # timestamps. CAS on the previous JSON prevents losing progress updates.
        for _ in range(5):
            with self.db.get_session() as session:
                row = session.get(WorkflowRun, run_id)
                if (
                    row is None
                    or row.run_type != "publication"
                    or row.status != "running"
                ):
                    raise RuntimeError(
                        "Checkpoint requires the owning running publication"
                    )
                old = row.run_metadata or {}
                items = {**old.get(section, {}), article_id: value}
                changed = session.execute(
                    update(WorkflowRun)
                    .where(
                        WorkflowRun.id == run_id,
                        WorkflowRun.status == "running",
                        WorkflowRun.run_metadata == old,
                    )
                    .values(
                        run_metadata={**old, section: items},
                        updated_at=datetime.now(timezone.utc),
                    )
                )
                if changed.rowcount == 1:
                    return
        raise RuntimeError("Checkpoint update conflicted repeatedly")

    def all(self, run_id: int) -> dict[str, PublicationCheckpoint]:
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            values = (row.run_metadata or {}).get("checkpoints", {}) if row else {}
        return _CHECKPOINTS.validate_python(values)

    def reject_invalid_wait(self, run_id: int, detail: str) -> bool:
        """Keep damaged evidence for inspection without starving other requests."""
        with self.db.get_session() as session:
            result = session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.run_type == "publication",
                    WorkflowRun.status == "waiting_for_image",
                )
                .values(
                    status="failed",
                    error_code="invalid_publication_checkpoint",
                    error_detail=detail,
                    heartbeat_at=None,
                    finished_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )
            return bool(result.rowcount == 1)

    def park(self, run_id: int, summary: dict) -> bool:
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            if row is None or row.status != "running":
                return False
            metadata = {**(row.run_metadata or {}), "summary": summary}
            result = session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.status == "running",
                )
                .values(
                    status="waiting_for_image",
                    run_metadata=metadata,
                    heartbeat_at=None,
                    finished_at=None,
                    error_code=None,
                    error_detail=None,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            return bool(result.rowcount == 1)

    def claim(self, run_id: int) -> bool:
        try:
            with self.db.get_session() as session:
                row = session.get(WorkflowRun, run_id)
                if row is None or row.status != "waiting_for_image":
                    return False
                previous = row.run_metadata or {}
                try:
                    result = session.execute(
                        update(WorkflowRun)
                        .where(
                            WorkflowRun.id == run_id,
                            WorkflowRun.status == "waiting_for_image",
                            WorkflowRun.run_metadata == previous,
                        )
                        .values(
                            status="queued",
                            run_metadata={**previous, "worker_pid": os.getpid()},
                            heartbeat_at=datetime.now(timezone.utc),
                            finished_at=None,
                            updated_at=datetime.now(timezone.utc),
                        )
                    )
                except IntegrityError:
                    # Expected race: another publication holds the global slot.
                    # Roll back here so get_session does not log it as an error.
                    session.rollback()
                    return False
                return bool(result.rowcount == 1)
        except IntegrityError:
            return False  # another queued/running publication owns the global slot

    def waiting(self) -> list[tuple[int, dict]]:
        with self.db.get_session() as session:
            return [
                (int(row.id), dict(row.run_metadata or {}))
                for row in session.execute(
                    select(WorkflowRun)
                    .where(
                        WorkflowRun.run_type == "publication",
                        WorkflowRun.status == "waiting_for_image",
                    )
                    .order_by(WorkflowRun.id)
                ).scalars()
            ]

    def reusable_request(
        self,
        *,
        article_id: int | None = None,
        article_url: str | None = None,
        article_ids: list[int] | None = None,
    ) -> tuple[int, bool] | None:
        """Return the same pending/completed source revision, never changed text.

        A waiting snapshot remains recoverable if the source row disappears.
        Finished evidence is reusable only when the current source still proves
        the same revision. Media and workflow metadata do not change that revision.
        """
        with self.db.get_session() as session:
            rows = session.execute(
                select(WorkflowRun)
                .where(
                    WorkflowRun.run_type == "publication",
                    WorkflowRun.status.in_(("waiting_for_image", "succeeded")),
                )
                .order_by(WorkflowRun.id.desc())
            ).scalars()
            for row in rows:
                metadata = row.run_metadata or {}
                requested = self._matching_request_ids(
                    metadata, article_id, article_url, article_ids
                )
                if not requested:
                    continue
                try:
                    values = _CHECKPOINTS.validate_python(
                        metadata.get("checkpoints", {})
                    )
                    outcomes = _OUTCOMES.validate_python(
                        metadata.get("item_outcomes", {})
                    )
                except ValueError as exc:
                    logger.error(
                        "Publication run {} has invalid checkpoint evidence: {}",
                        row.id,
                        exc,
                    )
                    continue
                checkpoints = [values[key] for key in requested if key in values]
                if any(key not in values and key not in outcomes for key in requested):
                    continue
                if article_ids is None and (
                    (checkpoints and checkpoints[0].status == "failed")
                    or (not checkpoints and outcomes[requested[0]].status == "failed")
                ):
                    continue
                if row.status == "succeeded" and len(checkpoints) != len(requested):
                    continue
                matches = all(
                    self._source_revision_matches(
                        session,
                        checkpoint,
                        allow_missing=row.status == "waiting_for_image",
                    )
                    for checkpoint in checkpoints
                )
                if matches:
                    complete = len(checkpoints) == len(requested) and all(
                        cp.status == "succeeded" for cp in checkpoints
                    )
                    if row.status == "waiting_for_image" or complete:
                        return int(row.id), complete
        return None

    @staticmethod
    def _matching_request_ids(
        metadata: dict,
        article_id: int | None,
        article_url: str | None,
        article_ids: list[int] | None,
    ) -> list[str]:
        ids = [str(i) for i in metadata.get("article_ids", [])]
        values = metadata.get("checkpoints", {})
        if article_ids is not None:
            requested = [str(i) for i in article_ids]
            return requested if ids == requested else []
        if article_id is not None:
            key = str(article_id)
            return (
                [key]
                if key in values or key == str(metadata.get("article_id")) or key in ids
                else []
            )
        if article_url and metadata.get("article_url") == article_url:
            return list(values)
        return []

    @staticmethod
    def _source_revision_matches(
        session: Session, checkpoint: PublicationCheckpoint, *, allow_missing: bool
    ) -> bool:
        source = (
            session.get(Article, int(checkpoint.article_id))
            if checkpoint.article_id.isdecimal()
            else None
        )
        if source is None:
            return allow_missing
        return all(
            checkpoint.article.get(field) is None
            or checkpoint.article[field] == getattr(source, field)
            for field in ("title", "url", "content", "summary", "source_id")
        )

    def supersede_changed_waits(
        self,
        session: Session,
        *,
        article_ids: list[str],
        article_url: str | None = None,
    ) -> None:
        """Cancel stale revisions in the SAME transaction that accepts a new run.

        Other siblings stay pending. A conflicting enqueue rolls this update back.
        """
        rows = session.execute(
            select(WorkflowRun).where(
                WorkflowRun.run_type == "publication",
                WorkflowRun.status == "waiting_for_image",
            )
        ).scalars()
        for row in rows:
            original = row.run_metadata or {}
            try:
                checkpoints = _CHECKPOINTS.validate_python(
                    original.get("checkpoints", {})
                )
            except ValueError as exc:
                logger.error(
                    "Publication run {} has invalid checkpoint evidence: {}",
                    row.id,
                    exc,
                )
                continue
            requested = (
                set(checkpoints)
                if article_url and original.get("article_url") == article_url
                else set(article_ids)
            )
            changed = {
                key
                for key, cp in checkpoints.items()
                if key in requested
                and cp.status in {"ready", "waiting_for_image"}
                and not self._source_revision_matches(session, cp, allow_missing=True)
            }
            if not changed:
                continue
            metadata = self._superseded_metadata(original, checkpoints, changed)
            pending = any(
                value["status"] in {"ready", "waiting_for_image"}
                for value in metadata["checkpoints"].values()
            )
            values = {
                "run_metadata": metadata,
                "updated_at": datetime.now(timezone.utc),
            }
            if not pending:
                values.update(
                    status="cancelled",
                    finished_at=datetime.now(timezone.utc),
                    heartbeat_at=None,
                    error_code="source_revision_superseded",
                    error_detail="A newer explicit request superseded this source revision.",
                )
            session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == row.id,
                    WorkflowRun.status == "waiting_for_image",
                    WorkflowRun.run_metadata == original,
                )
                .values(**values)
            )

    @staticmethod
    def _superseded_metadata(
        original: dict, checkpoints: dict[str, PublicationCheckpoint], changed: set[str]
    ) -> dict:
        outcomes = dict(original.get("item_outcomes", {}))
        for key in changed:
            checkpoints[key] = checkpoints[key].model_copy(update={"status": "failed"})
            outcomes[key] = PublicationItemOutcome(
                article_id=key,
                status="failed",
                editorial_completed_count=1,
                error_code="source_revision_superseded",
                message="A newer explicit request superseded this source revision.",
            ).model_dump(mode="json")
        summary = dict(original.get("summary", {}))
        summary["waiting_for_image_count"] = max(
            0, summary.get("waiting_for_image_count", 0) - len(changed)
        )
        summary["failed_count"] = summary.get("failed_count", 0) + len(changed)
        if "items" in summary:
            summary["items"] = [
                (
                    {
                        **item,
                        "status": "failed",
                        "message": outcomes[str(item.get("article_id"))]["message"],
                    }
                    if str(item.get("article_id")) in changed
                    else item
                )
                for item in summary["items"]
            ]
        return {
            **original,
            "summary": summary,
            "item_outcomes": outcomes,
            "checkpoints": {
                key: cp.model_dump(mode="json") for key, cp in checkpoints.items()
            },
        }

    def stranded_waits(self) -> list[StrandedWaitDecision]:
        """Failed runs that still hold a sealed ``waiting_for_image`` draft.

        Such a run failed while resuming (e.g. runs 222-241: the contract guard
        rejected the enriched snapshot), so the reconciler, which only reads
        ``waiting_for_image`` rows, never retries it. Read-only.
        """
        with self.db.get_session() as session:
            rows = session.execute(
                select(WorkflowRun)
                .where(
                    WorkflowRun.run_type == "publication",
                    WorkflowRun.status == "failed",
                )
                .order_by(WorkflowRun.id)
            ).scalars()
            return [
                self._stranded_decision(session, row)
                for row in rows
                if any(
                    isinstance(value, dict)
                    and value.get("status") == "waiting_for_image"
                    for value in (
                        (row.run_metadata or {}).get("checkpoints") or {}
                    ).values()
                )
            ]

    def requeue_stranded_wait(
        self, run_id: int, *, reason: str
    ) -> StrandedWaitDecision:
        """Return an eligible stranded run to ``waiting_for_image``.

        The reconciler then resumes the exact sealed draft (no LLM, no new
        evidence). The previous failure stays in ``run_metadata.requeues``.
        """
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            if row is None:
                return StrandedWaitDecision(run_id, (), False, "run not found")
            decision = self._stranded_decision(session, row)
            if not decision.eligible:
                return decision
            original = row.run_metadata or {}
            audit = {
                "requeued_at": datetime.now(timezone.utc).isoformat(),
                "reason": reason,
                "previous_error_code": row.error_code,
                "previous_error_detail": row.error_detail,
                "previous_finished_at": (
                    row.finished_at.isoformat() if row.finished_at else None
                ),
                # The failed attempt's summary moves here, so status readers
                # (admin GUI) show the parked draft, not the stale error.
                "previous_summary": original.get("summary"),
            }
            waiting = sum(
                1
                for cp in (original.get("checkpoints") or {}).values()
                if isinstance(cp, dict) and cp.get("status") == "waiting_for_image"
            )
            result = session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.status == "failed",
                    WorkflowRun.run_metadata == original,
                )
                .values(
                    status="waiting_for_image",
                    run_metadata={
                        **original,
                        "summary": {"waiting_for_image_count": waiting},
                        "requeues": [*original.get("requeues", []), audit],
                    },
                    heartbeat_at=None,
                    finished_at=None,
                    error_code=None,
                    error_detail=None,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            if result.rowcount != 1:
                return replace(
                    decision, eligible=False, reason="run changed concurrently"
                )
            return decision

    def _stranded_decision(
        self, session: Session, row: WorkflowRun
    ) -> StrandedWaitDecision:
        metadata = row.run_metadata or {}
        ids = tuple(sorted(_requested_article_ids(metadata)))

        def decide(eligible: bool, reason: str) -> StrandedWaitDecision:
            return StrandedWaitDecision(
                int(row.id), ids, eligible, reason, row.error_code
            )

        if row.run_type != "publication" or row.status != "failed":
            return decide(
                False, f"run is {row.run_type}/{row.status}, not a failed publication"
            )
        try:
            checkpoints = _CHECKPOINTS.validate_python(metadata.get("checkpoints", {}))
        except ValueError as exc:
            return decide(False, f"invalid checkpoint evidence: {exc}")
        blocker = self._checkpoint_blocker(
            session, checkpoints
        ) or self._newer_run_blocker(session, int(row.id), set(checkpoints))
        if blocker:
            return decide(False, blocker)
        return decide(True, "sealed draft still waiting; source unchanged")

    def _checkpoint_blocker(
        self, session: Session, checkpoints: dict[str, PublicationCheckpoint]
    ) -> str | None:
        if not any(cp.status == "waiting_for_image" for cp in checkpoints.values()):
            return "no sealed waiting_for_image draft"
        for key, cp in checkpoints.items():
            blocker = self._single_checkpoint_blocker(session, key, cp)
            if blocker:
                return blocker
        return None

    def _single_checkpoint_blocker(
        self, session: Session, key: str, cp: PublicationCheckpoint
    ) -> str | None:
        if cp.status not in {"waiting_for_image", "succeeded"}:
            return f"checkpoint {key} is {cp.status}"
        if not self._source_revision_matches(session, cp, allow_missing=True):
            return f"source article {key} changed after the draft was sealed"
        source = session.get(Article, int(key)) if key.isdecimal() else None
        if source is not None and source.published_url:
            return f"article {key} already published at {source.published_url}"
        return None

    @staticmethod
    def _newer_run_blocker(
        session: Session, run_id: int, article_ids: set[str]
    ) -> str | None:
        rows = session.execute(
            select(WorkflowRun).where(
                WorkflowRun.run_type == "publication",
                WorkflowRun.id > run_id,
                WorkflowRun.status.in_(_LIVE_OR_DONE),
            )
        ).scalars()
        for newer in rows:
            if article_ids & _requested_article_ids(newer.run_metadata or {}):
                return f"superseded by run {newer.id} ({newer.status})"
        return None

    def get_publication_date(self, run_id: int) -> date | None:
        """Return the durable UTC publication date materialized for ``run_id``.

        Reads ``run_metadata["publication_date"]`` (Plan 267), failing closed
        with ``ValueError`` if the key is present but malformed (blank, wrong
        type, or non-ISO). Pre-Plan-267 rows lacking the key fall back
        deterministically to their UTC ``started_at`` calendar date.
        """
        with self.db.get_session() as session:
            row = session.get(WorkflowRun, run_id)
            if row is None:
                return None
            meta = row.run_metadata or {}
            if "publication_date" in meta:
                raw = meta["publication_date"]
                if not isinstance(raw, str) or len(raw.strip()) != 10:
                    raise ValueError(
                        f"Malformed persisted publication_date for run {run_id}: {raw!r}"
                    )
                return date.fromisoformat(raw.strip())
            if row.started_at is not None:
                started = row.started_at
                if started.tzinfo is not None:
                    return started.astimezone(timezone.utc).date()
                return started.date()
            return None

    def standalone(
        self,
        article_ids: list[str],
        *,
        publication_date: date | None = None,
    ) -> int:
        now = datetime.now(timezone.utc)
        materialized_date = publication_date or now.date()
        with self.db.get_session() as session:
            row = WorkflowRun(
                run_type="publication",
                status="running",
                started_at=now,
                run_metadata={
                    "article_ids": article_ids,
                    "publication_date": materialized_date.isoformat(),
                    "standalone": True,
                    "worker_pid": os.getpid(),
                },
            )
            session.add(row)
            session.flush()
            return int(row.id)

    def finish_standalone(self, run_id: int, success: bool) -> None:
        with self.db.get_session() as session:
            session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == run_id,
                    WorkflowRun.status == "running",
                )
                .values(
                    status="succeeded" if success else "failed",
                    finished_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )

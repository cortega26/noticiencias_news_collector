"""Lifecycle repository — typed read/write access to Phase 3a's durable
lineage tables (Plan 060 / Phase 3b; ``publication_events`` added in Phase
5b).

Exposes the two tables that carry state — ``publication_attempts``
(append-only inserts, a raw CAS transition, and the audited
``apply_publication_transition`` that writes the state change and its
``publication_events`` row in one transaction) and ``editorial_decisions``
(append-only inserts). Phase 5b also adds the explicit legal-transition map
and the read queries the reconciler needs (lookup by ``refinery_id``, stale
attempt scan).

``workflow_runs`` and ``workflow_stage_attempts`` still get no methods here:
their owning workflows (``collection_run_workflow``,
``publication_run_workflow``) manage those rows directly, and a read method
with no caller would be dead code. Whichever future phase first needs a
shared read adds it alongside that caller.

Return types are plain frozen dataclasses, not the SQLAlchemy ORM model
instances and not raw dicts — these are backend-internal lifecycle records
with no cross-repo/frontend relevance, so (per this repo's own
``contracts/`` convention — contracts are explicitly cross-repo) they do
not belong in ``contracts/``.

CAS design note: this codebase has no existing "version column" precedent
anywhere. Every other write method (``mark_article_published`` and
neighbors in ``article_repository.py``) does a plain read-then-write, with
``reject_publication_attempts``/``complete_publication_attempts`` filtering
candidates by current state before touching them as the closest existing
analog. ``transition_publication_attempt`` below follows that same pattern
as a real ``UPDATE ... WHERE id = ... AND state = ...`` with a rowcount
check — no schema change, no new ``version`` column.
"""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from news_collector.utils.logger import get_logger

from .article_repository import set_pr_created_projection
from .models import PUBLICATION_EVENT_TYPE_VALUES
from .models import Article as _ArticleModel
from .models import EditorialDecision as _EditorialDecisionModel
from .models import PublicationAttemptRecord as _PublicationAttemptModel
from .models import PublicationEvent as _PublicationEventModel

logger = get_logger().create_module_logger(__name__)
_PULL_REQUEST_PATH_RE = re.compile(r"/pull/([1-9][0-9]*)(?:/.*)?$")


def _pull_request_number(pr_url: str | None) -> int | None:
    if not isinstance(pr_url, str):
        return None
    match = _PULL_REQUEST_PATH_RE.search(pr_url.rstrip("/"))
    return int(match.group(1)) if match else None


def _attempts_for_pull_request(
    session: Any, *, refinery_id: str, pull_request_number: int
) -> list[Any]:
    attempts = (
        session.query(_PublicationAttemptModel)
        .filter(_PublicationAttemptModel.refinery_id == refinery_id)
        .all()
    )
    return [
        attempt
        for attempt in attempts
        if _pull_request_number(attempt.pr_url) == pull_request_number
    ]


def _find_correlated_attempts(
    session: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
) -> list[Any]:
    matches = []
    for attempt in _attempts_for_pull_request(
        session, refinery_id=refinery_id, pull_request_number=pull_request_number
    ):
        audit_rows = (
            session.query(_PublicationEventModel)
            .filter(
                _PublicationEventModel.publication_attempt_id == attempt.id,
                _PublicationEventModel.event_type == "pr_created",
            )
            .all()
        )
        if any(
            isinstance(row.details, dict)
            and row.details.get("content_sha256") == content_sha256
            for row in audit_rows
        ):
            matches.append(attempt)
    return matches


# ---------------------------------------------------------------------------
# Legacy audit-state vocabulary
# ---------------------------------------------------------------------------
#
# `article_metadata["audit"]["state"]` is a free-form string: the admin API
# (`AdminAuditStatusUpdate.audit_status`) accepts any value with no
# validator, and `RefineryEngine._record_audit_status` itself writes several
# distinct values (`audit_pending`, `audit_skipped`,
# `audit_skipped_backpressure`, `audit_failed`, `audit_passed`).
# `editorial_decisions.outcome` is constrained by a CHECK to exactly
# `pass`/`fail`/`accept`/`reject` (see `EDITORIAL_DECISION_OUTCOME_VALUES`
# in models.py), so — unlike `publication_attempts.state`, whose three
# legacy values already match `PUBLICATION_ATTEMPT_STATE_VALUES` exactly —
# the legacy audit vocabulary cannot be stored verbatim.
#
# This is an explicit, closed mapping, not substring matching: a free-form
# value must never be silently guessed into an outcome. Anything not in
# this map — including `audit_pending`/`audit_skipped*`, which are not
# decisions at all, just in-progress or skipped states — maps to `None`:
# "no decision to record," not "reject."
AUDIT_LEGACY_STATE_TO_OUTCOME: dict[str, str] = {
    "audit_passed": "pass",
    "passed": "pass",
    "audit_failed": "fail",
    "failed": "fail",
}


def map_legacy_audit_outcome(state: str | None) -> str | None:
    """Map a legacy ``article_metadata["audit"]["state"]`` value to an
    ``editorial_decisions.outcome`` enum value.

    Returns ``None`` when ``state`` does not represent a completed
    decision (non-terminal, e.g. ``"audit_pending"``, or unrecognized) —
    callers must treat that as "nothing to record here," never as an
    implicit reject.
    """
    if state is None:
        return None
    return AUDIT_LEGACY_STATE_TO_OUTCOME.get(state)


# ---------------------------------------------------------------------------
# Legal publication-attempt transitions (Plan 060 / Phase 5b)
# ---------------------------------------------------------------------------
#
# The state machine `publication_attempts.state` actually follows in this
# system. `PUBLISHING -> REJECTED`/`COMPLETED` are deliberately legal: a
# webhook callback can race ahead of `mark_article_published`'s own
# best-effort dual-write, leaving the row in PUBLISHING when the validation/
# deploy callback lands (see `test_reject_reads_actual_current_state_not_
# assumed_pr_created`, plan 3c). REJECTED/COMPLETED are terminal — a replay
# must never resurrect or overwrite a finished attempt. Any state not listed
# as a key (including unknown/future values) permits no transition.
#
# One narrow exception lives outside this table (plan 243): a deploy callback
# for the same article and PR completes an attempt that a failed Content Guard
# check had rejected. The PR stayed open, was fixed and merged; the site
# serves the article. See `_deploy_overrides_check_failure`.
LEGAL_PUBLICATION_TRANSITIONS: dict[str, frozenset[str]] = {
    "PUBLISHING": frozenset({"PR_CREATED", "REJECTED", "COMPLETED"}),
    "PR_CREATED": frozenset({"REJECTED", "COMPLETED"}),
    "REJECTED": frozenset(),
    "COMPLETED": frozenset(),
}

PUBLICATION_ATTEMPT_TERMINAL_STATES = ("REJECTED", "COMPLETED")


def is_legal_publication_transition(from_state: str, to_state: str) -> bool:
    """Pure predicate: is ``from_state -> to_state`` a legal attempt
    transition? Unknown states permit nothing."""
    return to_state in LEGAL_PUBLICATION_TRANSITIONS.get(from_state, frozenset())


# ---------------------------------------------------------------------------
# Read-side dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PublicationAttemptView:
    """Read projection of one ``publication_attempts`` row."""

    id: int
    article_id: int
    refinery_id: str
    attempt_number: int
    state: str
    pr_url: str | None
    branch_name: str | None
    started_at: datetime
    finished_at: datetime | None
    details: dict[str, Any] | None
    created_at: datetime


@dataclass(frozen=True)
class PublicationEventView:
    """Read projection of one ``publication_events`` row."""

    id: int
    publication_attempt_id: int
    event_type: str
    occurred_at: datetime
    details: dict[str, Any] | None
    created_at: datetime


@dataclass(frozen=True)
class PublicationCallbackApplyResult:
    """Auditable result of one attempt-correlated frontend callback."""

    matched: bool
    transitioned: bool
    recorded: bool = False
    attempt_id: int | None = None
    state: str | None = None
    article_updated: bool = False
    reason: str = ""


@dataclass(frozen=True)
class _CorrelatedCallbackContext:
    attempt: Any
    article: Any | None
    article_metadata: dict[str, Any]
    current_attempt: bool
    overrides_check_failure: bool = False
    drift_from: str | None = None

    def evidence(self, content_sha256: str) -> dict[str, Any]:
        """Extra event details when the deploy differs from the PR as created."""
        extra: dict[str, Any] = {}
        if self.drift_from is not None:
            extra["content_drift"] = {
                "pr_created_sha256": self.drift_from,
                "deployed_sha256": content_sha256,
            }
        if self.overrides_check_failure:
            extra["supersedes_check_failure"] = True
        return extra


def _match_callback_attempt(
    session: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
) -> tuple[Any | None, str | None]:
    if not refinery_id.strip():
        return None, "invalid_refinery_id"
    matches = _find_correlated_attempts(
        session,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
    )
    if not matches:
        return None, "attempt_not_found"
    if len(matches) != 1:
        return None, "ambiguous_attempt_reference"
    return matches[0], None


def _match_deploy_attempt(
    session: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
) -> tuple[Any | None, str | None, str | None]:
    """Exact artifact first; else the only attempt behind that PR (plan 243).

    A PR edited before its merge (a broken link fixed by hand) deploys bytes
    that differ from the ones recorded at ``pr_created``. The PR number still
    names one attempt, so the deploy completes it and records the drift. Two
    attempts behind one PR stay ambiguous: nothing is guessed.
    Returns ``(attempt, error, pr_created_sha256 when drifted)``.
    """
    attempt, error = _match_callback_attempt(
        session,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
    )
    if attempt is not None or error != "attempt_not_found":
        return attempt, error, None
    same_pr = _attempts_for_pull_request(
        session, refinery_id=refinery_id, pull_request_number=pull_request_number
    )
    if len(same_pr) != 1:
        reason = "ambiguous_attempt_reference" if same_pr else "attempt_not_found"
        return None, reason, None
    return same_pr[0], None, _pr_created_content_sha256(session, same_pr[0].id)


def _rejected_by_check(session: Any, attempt_id: int) -> bool:
    """True when the attempt's rejection came from a failed Content Guard run."""
    rows = (
        session.query(_PublicationEventModel)
        .filter(
            _PublicationEventModel.publication_attempt_id == attempt_id,
            _PublicationEventModel.event_type == "rejected",
        )
        .all()
    )
    return bool(rows) and all(
        isinstance(row.details, dict)
        and row.details.get("event") == "validation_result"
        for row in rows
    )


def _deploy_overrides_check_failure(
    session: Any, attempt: Any, target_state: str
) -> bool:
    """A deploy supersedes only a check-failure rejection (plan 243).

    Rejections for a PR closed unmerged, a superseded attempt or a legacy
    projection stay terminal.
    """
    return (
        target_state == "COMPLETED"
        and attempt.state == "REJECTED"
        and _rejected_by_check(session, attempt.id)
    )


def _resolve_callback_attempt(
    session: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    target_state: str,
) -> tuple[Any | None, str | None, str | None]:
    if target_state == "COMPLETED":
        return _match_deploy_attempt(
            session,
            refinery_id=refinery_id,
            pull_request_number=pull_request_number,
            content_sha256=content_sha256,
        )
    attempt, error = _match_callback_attempt(
        session,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
    )
    return attempt, error, None


def _callback_state_conflict(
    attempt: Any, target_state: str
) -> PublicationCallbackApplyResult | None:
    if attempt.state == target_state:
        return PublicationCallbackApplyResult(
            matched=True,
            transitioned=False,
            attempt_id=attempt.id,
            state=attempt.state,
            reason="already_applied",
        )
    if attempt.state in ("REJECTED", "COMPLETED"):
        return PublicationCallbackApplyResult(
            matched=True,
            transitioned=False,
            attempt_id=attempt.id,
            state=attempt.state,
            reason="terminal_state_conflict",
        )
    if attempt.state not in ("PUBLISHING", "PR_CREATED"):
        return PublicationCallbackApplyResult(
            matched=True,
            transitioned=False,
            attempt_id=attempt.id,
            state=attempt.state,
            reason="attempt_not_in_flight",
        )
    return None


def _callback_projection_context(
    attempt: Any, article: Any | None
) -> tuple[dict[str, Any], bool]:
    attempt_details = attempt.details if isinstance(attempt.details, dict) else {}
    attempt_token = attempt_details.get("publication_attempt_id")
    article_metadata = dict(article.article_metadata or {}) if article else {}
    current_attempt = bool(attempt_token) and (
        article_metadata.get("publication_attempt_id") == attempt_token
    )
    return article_metadata, current_attempt


def _callback_projection_conflict(
    attempt: Any,
    article: Any | None,
    *,
    current_attempt: bool,
    target_state: str,
) -> PublicationCallbackApplyResult | None:
    if not current_attempt or article is None:
        return None
    article_state = article.processing_status
    conflict_reason = (
        "article_already_completed"
        if target_state == "REJECTED" and article_state == "completed"
        else (
            "article_already_rejected"
            if target_state == "COMPLETED" and article_state == "rejected"
            else None
        )
    )
    if conflict_reason is None:
        return None
    return PublicationCallbackApplyResult(
        matched=True,
        transitioned=False,
        attempt_id=attempt.id,
        state=attempt.state,
        reason=conflict_reason,
    )


def _prepare_correlated_callback(
    session: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    target_state: str,
) -> tuple[_CorrelatedCallbackContext | None, PublicationCallbackApplyResult | None]:
    attempt, match_error, drift_from = _resolve_callback_attempt(
        session,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
        target_state=target_state,
    )
    if attempt is None:
        return None, PublicationCallbackApplyResult(
            matched=False,
            transitioned=False,
            reason=match_error or "attempt_not_found",
        )

    overrides = _deploy_overrides_check_failure(session, attempt, target_state)
    conflict = None if overrides else _callback_state_conflict(attempt, target_state)
    if conflict is not None:
        return None, conflict

    article = (
        session.query(_ArticleModel)
        .filter(_ArticleModel.id == attempt.article_id)
        .first()
    )
    article_metadata, current_attempt = _callback_projection_context(attempt, article)
    if not overrides:
        conflict = _callback_projection_conflict(
            attempt, article, current_attempt=current_attempt, target_state=target_state
        )
        if conflict is not None:
            return None, conflict
    return (
        _CorrelatedCallbackContext(
            attempt=attempt,
            article=article,
            article_metadata=article_metadata,
            current_attempt=current_attempt,
            overrides_check_failure=overrides,
            drift_from=drift_from,
        ),
        None,
    )


def _projectable(
    article: Any, current_attempt: bool, callback_details: dict[str, Any]
) -> bool:
    """Only the current attempt moves the article, and only from in flight.

    A deploy that supersedes a check failure may also move it from
    ``rejected`` (plan 243).
    """
    if not current_attempt:
        return False
    projectable = {"publishing"}
    if callback_details.get("supersedes_check_failure"):
        projectable.add("rejected")
    return article.processing_status in projectable


def _project_correlated_callback(
    article: Any | None,
    article_metadata: dict[str, Any],
    *,
    current_attempt: bool,
    refinery_id: str,
    target_state: str,
    callback_details: dict[str, Any],
    deploy_url: str | None,
    now: datetime,
) -> bool:
    if article is None or not _projectable(article, current_attempt, callback_details):
        return False

    publication = dict(article_metadata.get("publication") or {})
    if publication.get("refinery_id") not in (None, refinery_id):
        return False
    if target_state == "REJECTED":
        article.processing_status = "rejected"
        publication.update(
            {
                "state": "REJECTED",
                "reason": callback_details.get("reason", ""),
                "updated_at": now.isoformat(),
            }
        )
    else:
        article.processing_status = "completed"
        article.published_at = now
        if deploy_url:
            article.published_url = deploy_url
        publication.update({"state": "COMPLETED", "updated_at": now.isoformat()})
    article_metadata["publication"] = publication
    article.article_metadata = article_metadata
    return True


def _append_correlated_publication_event(
    session: Any,
    attempt_id: int,
    *,
    event_type: str,
    occurred_at: datetime,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    deploy_url: str | None,
    callback_details: dict[str, Any],
    article_updated: bool,
) -> None:
    session.add(
        _PublicationEventModel(
            publication_attempt_id=attempt_id,
            event_type=event_type,
            occurred_at=occurred_at,
            details={
                **callback_details,
                "refinery_id": refinery_id,
                "pull_request_number": pull_request_number,
                "content_sha256": content_sha256,
                "deploy_url": deploy_url,
                "article_projection_updated": article_updated,
            },
        )
    )


def _update_correlated_projection_and_record_event(
    session: Any,
    attempt: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    target_state: str,
    event_type: str,
    callback_details: dict[str, Any],
    deploy_url: str | None,
    article: Any | None,
    article_metadata: dict[str, Any],
    current_attempt: bool,
    now: datetime,
) -> bool:
    article_updated = _project_correlated_callback(
        article,
        article_metadata,
        current_attempt=current_attempt,
        refinery_id=refinery_id,
        target_state=target_state,
        callback_details=callback_details,
        deploy_url=deploy_url,
        now=now,
    )
    _append_correlated_publication_event(
        session,
        attempt.id,
        event_type=event_type,
        occurred_at=now,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
        deploy_url=deploy_url,
        callback_details=callback_details,
        article_updated=article_updated,
    )
    return article_updated


def _concurrent_callback_result(attempt: Any) -> PublicationCallbackApplyResult:
    return PublicationCallbackApplyResult(
        matched=True,
        transitioned=False,
        attempt_id=attempt.id,
        state=attempt.state,
        reason="concurrent_state_change",
    )


def _reconciliation_is_current_attempt(
    session: Any, attempt: Any, article: Any | None
) -> tuple[dict[str, Any], bool]:
    """Projection context for an evidence-backed reconciliation (plan 198).

    Same token rule as callbacks; attempts written before the
    ``publication_attempt_id`` token existed are current when they are the
    article's latest attempt and the article points at no other attempt.
    """
    article_metadata, current_attempt = _callback_projection_context(attempt, article)
    if current_attempt or article is None:
        return article_metadata, current_attempt
    attempt_details = attempt.details if isinstance(attempt.details, dict) else {}
    if attempt_details.get("publication_attempt_id"):
        return article_metadata, False
    if article_metadata.get("publication_attempt_id"):
        return article_metadata, False
    latest_id = (
        session.query(func.max(_PublicationAttemptModel.id))
        .filter(_PublicationAttemptModel.article_id == attempt.article_id)
        .scalar()
    )
    return article_metadata, latest_id == attempt.id


def _reconciliation_state_refusal(
    attempt: Any | None, target_state: str
) -> PublicationCallbackApplyResult | None:
    """Refuse anything but a ``PR_CREATED`` attempt (plan 198)."""
    if attempt is None:
        return PublicationCallbackApplyResult(
            matched=False, transitioned=False, reason="attempt_not_found"
        )
    if attempt.state == "PR_CREATED":
        return None
    return _callback_state_conflict(attempt, target_state) or (
        PublicationCallbackApplyResult(
            matched=True,
            transitioned=False,
            attempt_id=attempt.id,
            state=attempt.state,
            reason="attempt_not_in_flight",
        )
    )


def _pr_created_content_sha256(session: Any, attempt_id: int) -> str:
    rows = (
        session.query(_PublicationEventModel)
        .filter(
            _PublicationEventModel.publication_attempt_id == attempt_id,
            _PublicationEventModel.event_type == "pr_created",
        )
        .all()
    )
    for row in rows:
        if isinstance(row.details, dict) and row.details.get("content_sha256"):
            return str(row.details["content_sha256"])
    return ""


def _persist_correlated_publication_callback(
    session: Any,
    attempt: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    target_state: str,
    event_type: str,
    callback_details: dict[str, Any],
    deploy_url: str | None,
    article: Any | None,
    article_metadata: dict[str, Any],
    current_attempt: bool,
    occurred_at: datetime | None = None,
) -> PublicationCallbackApplyResult:
    now = occurred_at or datetime.now(timezone.utc)
    changed = _transition_correlated_attempt(
        session, attempt.id, attempt.state, target_state, now
    )
    if not changed:
        return _concurrent_callback_result(attempt)

    article_updated = _update_correlated_projection_and_record_event(
        session,
        attempt,
        refinery_id=refinery_id,
        pull_request_number=pull_request_number,
        content_sha256=content_sha256,
        target_state=target_state,
        event_type=event_type,
        callback_details=callback_details,
        deploy_url=deploy_url,
        article=article,
        article_metadata=article_metadata,
        current_attempt=current_attempt,
        now=now,
    )
    return PublicationCallbackApplyResult(
        matched=True,
        transitioned=True,
        recorded=True,
        attempt_id=attempt.id,
        state=target_state,
        article_updated=article_updated,
        reason="transitioned" if article_updated else "attempt_only",
    )


def _transition_correlated_attempt(
    session: Any,
    attempt_id: int,
    from_state: str,
    target_state: str,
    now: datetime,
) -> bool:
    result = session.execute(
        update(_PublicationAttemptModel)
        .where(
            _PublicationAttemptModel.id == attempt_id,
            _PublicationAttemptModel.state == from_state,
        )
        .values(state=target_state, finished_at=now)
    )
    return bool(result.rowcount == 1)


def _correlated_check_pass_conflict(
    session: Any, attempt: Any, content_sha256: str
) -> PublicationCallbackApplyResult | None:
    if attempt.state in ("REJECTED", "COMPLETED"):
        return PublicationCallbackApplyResult(
            matched=True,
            transitioned=False,
            attempt_id=attempt.id,
            state=attempt.state,
            reason="terminal_attempt",
        )

    prior_passes = (
        session.query(_PublicationEventModel)
        .filter(
            _PublicationEventModel.publication_attempt_id == attempt.id,
            _PublicationEventModel.event_type == "check_passed",
        )
        .all()
    )
    already_recorded = any(
        isinstance(row.details, dict)
        and row.details.get("content_sha256") == content_sha256
        for row in prior_passes
    )
    if not already_recorded:
        return None
    return PublicationCallbackApplyResult(
        matched=True,
        transitioned=False,
        attempt_id=attempt.id,
        state=attempt.state,
        reason="already_recorded",
    )


def _append_correlated_check_pass_event(
    session: Any,
    attempt: Any,
    *,
    refinery_id: str,
    pull_request_number: int,
    content_sha256: str,
    callback_details: dict[str, Any],
) -> PublicationCallbackApplyResult:
    now = datetime.now(timezone.utc)
    session.add(
        _PublicationEventModel(
            publication_attempt_id=attempt.id,
            event_type="check_passed",
            occurred_at=now,
            details={
                **callback_details,
                "refinery_id": refinery_id,
                "pull_request_number": pull_request_number,
                "content_sha256": content_sha256,
            },
        )
    )
    return PublicationCallbackApplyResult(
        matched=True,
        transitioned=False,
        recorded=True,
        attempt_id=attempt.id,
        state=attempt.state,
        reason="check_passed_recorded",
    )


@dataclass(frozen=True)
class EditorialDecisionView:
    """Read projection of one ``editorial_decisions`` row."""

    id: int
    article_id: int | None
    decision_type: str
    outcome: str
    reason: str | None
    decided_at: datetime
    details: dict[str, Any] | None
    created_at: datetime


def _to_publication_attempt_view(
    row: _PublicationAttemptModel,
) -> PublicationAttemptView:
    return PublicationAttemptView(
        id=row.id,
        article_id=row.article_id,
        refinery_id=row.refinery_id,
        attempt_number=row.attempt_number,
        state=row.state,
        pr_url=row.pr_url,
        branch_name=row.branch_name,
        started_at=row.started_at,
        finished_at=row.finished_at,
        details=row.details,
        created_at=row.created_at,
    )


def _to_publication_event_view(row: _PublicationEventModel) -> PublicationEventView:
    return PublicationEventView(
        id=row.id,
        publication_attempt_id=row.publication_attempt_id,
        event_type=row.event_type,
        occurred_at=row.occurred_at,
        details=row.details,
        created_at=row.created_at,
    )


def _to_editorial_decision_view(row: _EditorialDecisionModel) -> EditorialDecisionView:
    return EditorialDecisionView(
        id=row.id,
        article_id=row.article_id,
        decision_type=row.decision_type,
        outcome=row.outcome,
        reason=row.reason,
        decided_at=row.decided_at,
        details=row.details,
        created_at=row.created_at,
    )


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


class LifecycleRepository:
    """Typed repository for the durable lifecycle tables Phase 3a added.

    Receives a DatabaseManager (or any object with ``get_session()``) as its
    session provider, matching
    :class:`~news_collector.storage.article_repository.ArticleRepository`
    and :class:`~news_collector.storage.source_repository.SourceRepository`.
    """

    def __init__(self, db_manager: Any) -> None:
        self._db = db_manager

    @contextmanager
    def _session(self):
        with self._db.get_session() as session:
            yield session

    # ------------------------------------------------------------------
    # publication_attempts — append-only inserts + CAS transition
    # ------------------------------------------------------------------

    @staticmethod
    def _lock_pre_pr_article(session: Any, article_id: int) -> Any:
        article = session.get(_ArticleModel, article_id)
        if article is None or article.processing_status != "publishing":
            return None
        metadata = article.article_metadata or {}
        if metadata.get("publication") or not metadata.get("publishing_branch"):
            return None
        # SQLite has no row-level SELECT FOR UPDATE. A guarded write acquires
        # the writer lock and rejects changes since the current read.
        locked = session.execute(
            update(_ArticleModel)
            .where(
                _ArticleModel.id == article_id,
                _ArticleModel.processing_status == "publishing",
                _ArticleModel.article_metadata == article.article_metadata,
            )
            .values(article_metadata=article.article_metadata)
            .execution_options(synchronize_session=False)
        )
        return article if locked.rowcount == 1 else None

    @staticmethod
    def _recovery_rows(
        session: Session, article_id: int
    ) -> list[_PublicationAttemptModel]:
        return (
            session.query(_PublicationAttemptModel)
            .filter(_PublicationAttemptModel.article_id == article_id)
            .order_by(
                _PublicationAttemptModel.attempt_number.desc(),
                _PublicationAttemptModel.id.desc(),
            )
            .all()
        )

    def adopt_legacy_recovery(
        self, article_id: int, branch: str, digest: str, started_at: str | None
    ) -> str | None:
        with self._session() as session:
            article = self._lock_pre_pr_article(session, article_id)
            if article is None:
                return None
            metadata = dict(article.article_metadata)
            if (
                metadata.get("publishing_branch"),
                metadata.get("publishing_started_at"),
            ) != (branch, started_at):
                return None
            rows = self._recovery_rows(session, article_id)
            return self._adopt_recovery_row(session, article, rows, branch, digest)

    def _adopt_recovery_row(
        self,
        session: Session,
        article: _ArticleModel,
        rows: list[_PublicationAttemptModel],
        branch: str,
        digest: str,
    ) -> str | None:
        if rows and not self._has_one_current_publishing_row(rows):
            return None
        metadata = dict(article.article_metadata or {})
        token = metadata.get("publication_attempt_id")
        if token:
            if rows and self._matches_adopted_recovery(
                rows[0], metadata, branch, token, digest
            ):
                return str(token)
            return None

        row = (
            rows[0]
            if rows
            else _PublicationAttemptModel(
                article_id=article.id,
                refinery_id=str(article.id),
                attempt_number=1,
                state="PUBLISHING",
                started_at=datetime.now(timezone.utc),
            )
        )
        return self._claim_tokenless_recovery(session, article, row, branch, digest)

    @staticmethod
    def _has_one_current_publishing_row(rows: list[_PublicationAttemptModel]) -> bool:
        return (
            rows[0].state == "PUBLISHING"
            and sum(row.state == "PUBLISHING" for row in rows) == 1
        )

    def _matches_adopted_recovery(
        self,
        row: _PublicationAttemptModel,
        metadata: dict,
        branch: str,
        token: str,
        digest: str,
    ) -> bool:
        return metadata.get(
            "legacy_recovery_sha256"
        ) == digest and self._matches_recovery_row(row, branch, token, digest)

    @staticmethod
    def _claim_tokenless_recovery(
        session: Session,
        article: _ArticleModel,
        row: _PublicationAttemptModel,
        branch: str,
        digest: str,
    ) -> str | None:
        details = dict(row.details or {})
        if (
            details.get("publication_attempt_id")
            or row.branch_name not in (None, branch)
            or row.pr_url
            or row.refinery_id != str(article.id)
        ):
            return None
        token = uuid4().hex
        details.update(publication_attempt_id=token, content_sha256=digest)
        row.details = details
        row.branch_name = branch
        article.article_metadata = {
            **(article.article_metadata or {}),
            "publication_attempt_id": token,
            "legacy_recovery_sha256": digest,
        }
        session.add(row)
        return token

    @staticmethod
    def _matches_recovery_row(row: Any, branch: str, token: str, digest: str) -> bool:
        details = row.details or {}
        return (
            row.state == "PUBLISHING"
            and row.branch_name == branch
            and row.pr_url is None
            and details.get("publication_attempt_id") == token
            and details.get("content_sha256") == digest
        )

    def finish_legacy_recovery(self, article_id: int, token: str, pr_url: str) -> bool:
        with self._session() as session:
            article = self._lock_pre_pr_article(session, article_id)
            if article is None:
                return False
            metadata = dict(article.article_metadata)
            digest = metadata.get("legacy_recovery_sha256")
            if not digest or metadata.get("publication_attempt_id") != token:
                return False
            rows = self._recovery_rows(session, article_id)
            if not rows or not self._matches_recovery_row(
                rows[0], metadata["publishing_branch"], token, digest
            ):
                return False
            row = rows[0]
            changed = session.execute(
                update(_PublicationAttemptModel)
                .where(
                    _PublicationAttemptModel.id == row.id,
                    _PublicationAttemptModel.state == "PUBLISHING",
                    _PublicationAttemptModel.pr_url.is_(None),
                    _PublicationAttemptModel.details == row.details,
                )
                .values(state="PR_CREATED", pr_url=pr_url)
                .execution_options(synchronize_session=False)
            )
            if changed.rowcount != 1:
                return False
            refinery_id = str(article_id)
            set_pr_created_projection(metadata, pr_url, refinery_id, token, digest)
            metadata.pop("legacy_recovery_sha256", None)
            article.article_metadata = metadata
            session.add(
                _PublicationEventModel(
                    publication_attempt_id=row.id,
                    event_type="pr_created",
                    occurred_at=datetime.now(timezone.utc),
                    details={
                        "pr_url": pr_url,
                        "refinery_id": refinery_id,
                        "publication_attempt_id": token,
                        "content_sha256": digest,
                    },
                )
            )
            return True

    def record_publication_attempt(
        self,
        article_id: int,
        *,
        refinery_id: str,
        state: str,
        started_at: datetime,
        pr_url: str | None = None,
        branch_name: str | None = None,
        finished_at: datetime | None = None,
        details: dict[str, Any] | None = None,
        attempt_number: int | None = None,
    ) -> PublicationAttemptView:
        """Insert a new ``publication_attempts`` row (append pattern: each
        real attempt is its own row).

        ``attempt_number`` defaults to ``COUNT(*) + 1`` scoped to
        ``article_id`` when omitted — the real-attempt path, for future
        (Phase 3c) callers. The Phase 3b backfill is always attempt 1 by
        construction (legacy ``article_metadata["publication"]`` only ever
        records the article's *current* state, never a history of prior
        attempts) and passes ``attempt_number=1`` explicitly rather than
        relying on this default.
        """
        with self._session() as session:
            if attempt_number is None:
                count = (
                    session.query(func.count(_PublicationAttemptModel.id))
                    .filter(_PublicationAttemptModel.article_id == article_id)
                    .scalar()
                )
                attempt_number = int(count or 0) + 1

            row = _PublicationAttemptModel(
                article_id=article_id,
                refinery_id=refinery_id,
                attempt_number=attempt_number,
                state=state,
                pr_url=pr_url,
                branch_name=branch_name,
                started_at=started_at,
                finished_at=finished_at,
                details=details,
            )
            session.add(row)
            session.flush()
            view = _to_publication_attempt_view(row)
            logger.info(
                "Recorded publication attempt {} for article {} (state={})",
                view.id,
                article_id,
                state,
            )
            return view

    def transition_publication_attempt(
        self,
        attempt_id: int,
        *,
        from_state: str,
        to_state: str,
        **fields: Any,
    ) -> bool:
        """Compare-and-set state transition:
        ``UPDATE publication_attempts SET state = to_state, ... WHERE id =
        attempt_id AND state = from_state``.

        Returns ``True`` iff exactly one row was updated, ``False`` for an
        already-transitioned or nonexistent row — a normal CAS miss, which
        this method does not raise for. The caller decides how to handle
        ``False``.
        """
        with self._session() as session:
            values: dict[str, Any] = {"state": to_state, **fields}
            result = session.execute(
                update(_PublicationAttemptModel)
                .where(
                    _PublicationAttemptModel.id == attempt_id,
                    _PublicationAttemptModel.state == from_state,
                )
                .values(**values)
            )
            updated = bool(result.rowcount == 1)
            if not updated:
                logger.info(
                    "CAS miss transitioning publication attempt {} ({} -> {}): "
                    "already transitioned or nonexistent.",
                    attempt_id,
                    from_state,
                    to_state,
                )
            return updated

    def apply_publication_transition(
        self,
        attempt_id: int,
        *,
        from_state: str,
        to_state: str,
        event_type: str,
        details: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        **fields: Any,
    ) -> bool:
        """Legality-checked CAS that appends its ``publication_events`` row
        in the same transaction as the state change (Plan 060 / Phase 5b).

        Returns ``True`` iff both the transition and the event were written.
        An unknown ``event_type`` or an illegal ``from_state -> to_state``
        pair is refused up front (logged, no write at all). A CAS miss is a
        normal ``False`` that appends no event, because nothing changed.
        """
        if not self._audited_transition_is_legal(
            attempt_id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
        ):
            return False
        return self._write_audited_transition(
            attempt_id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
            details=details,
            occurred_at=occurred_at,
            **fields,
        )

    def apply_correlated_publication_callback(
        self,
        *,
        refinery_id: str,
        pull_request_number: int,
        content_sha256: str,
        target_state: str,
        callback_details: dict[str, Any],
        deploy_url: str | None = None,
        occurred_at: datetime | None = None,
    ) -> PublicationCallbackApplyResult:
        """Apply a callback only to its uniquely correlated PR artifact.

        ``occurred_at`` lets a replay of stored deploy evidence keep the time
        the deploy really happened (plan 243); live callbacks use now.
        """
        event_type = {"REJECTED": "rejected", "COMPLETED": "deployed"}.get(target_state)
        if event_type is None:
            raise ValueError(f"Unsupported callback target state: {target_state!r}")

        with self._session() as session:
            context, failure = _prepare_correlated_callback(
                session,
                refinery_id=refinery_id,
                pull_request_number=pull_request_number,
                content_sha256=content_sha256,
                target_state=target_state,
            )
            if failure is not None:
                return failure
            assert context is not None
            return _persist_correlated_publication_callback(
                session,
                context.attempt,
                refinery_id=refinery_id,
                pull_request_number=pull_request_number,
                content_sha256=content_sha256,
                target_state=target_state,
                event_type=event_type,
                callback_details={
                    **callback_details,
                    **context.evidence(content_sha256),
                },
                deploy_url=deploy_url,
                article=context.article,
                article_metadata=context.article_metadata,
                current_attempt=context.current_attempt,
                occurred_at=occurred_at,
            )

    def apply_reconciled_pull_request_outcome(
        self,
        attempt_id: int,
        *,
        target_state: str,
        evidence: dict[str, Any],
        deploy_url: str | None,
        occurred_at: datetime,
    ) -> PublicationCallbackApplyResult:
        """Close a ``PR_CREATED`` attempt from external PR evidence (plan 198).

        One transaction: CAS ``PR_CREATED -> target_state``, the audit event
        and, when the attempt is the article's current one, the article
        projection. Any other attempt state is reported, never overwritten.
        """
        event_type = {"REJECTED": "rejected", "COMPLETED": "deployed"}.get(target_state)
        if event_type is None:
            raise ValueError(f"Unsupported reconciliation state: {target_state!r}")
        with self._session() as session:
            attempt = (
                session.query(_PublicationAttemptModel)
                .filter(_PublicationAttemptModel.id == attempt_id)
                .first()
            )
            refusal = _reconciliation_state_refusal(attempt, target_state)
            if refusal is not None:
                return refusal
            article = (
                session.query(_ArticleModel)
                .filter(_ArticleModel.id == attempt.article_id)
                .first()
            )
            article_metadata, current_attempt = _reconciliation_is_current_attempt(
                session, attempt, article
            )
            conflict = _callback_projection_conflict(
                attempt,
                article,
                current_attempt=current_attempt,
                target_state=target_state,
            )
            if conflict is not None:
                return conflict
            return _persist_correlated_publication_callback(
                session,
                attempt,
                refinery_id=attempt.refinery_id,
                pull_request_number=_pull_request_number(attempt.pr_url) or 0,
                content_sha256=_pr_created_content_sha256(session, attempt.id),
                target_state=target_state,
                event_type=event_type,
                callback_details=evidence,
                deploy_url=deploy_url,
                article=article,
                article_metadata=article_metadata,
                current_attempt=current_attempt,
                occurred_at=occurred_at,
            )

    def record_correlated_check_passed(
        self,
        *,
        refinery_id: str,
        pull_request_number: int,
        content_sha256: str,
        callback_details: dict[str, Any],
    ) -> PublicationCallbackApplyResult:
        """Record one exact content-check pass without changing attempt state."""
        with self._session() as session:
            attempt, match_error = _match_callback_attempt(
                session,
                refinery_id=refinery_id,
                pull_request_number=pull_request_number,
                content_sha256=content_sha256,
            )
            if attempt is None:
                return PublicationCallbackApplyResult(
                    matched=False,
                    transitioned=False,
                    reason=match_error or "attempt_not_found",
                )
            conflict = _correlated_check_pass_conflict(session, attempt, content_sha256)
            if conflict is not None:
                return conflict
            return _append_correlated_check_pass_event(
                session,
                attempt,
                refinery_id=refinery_id,
                pull_request_number=pull_request_number,
                content_sha256=content_sha256,
                callback_details=callback_details,
            )

    @staticmethod
    def _audited_transition_is_legal(
        attempt_id: int,
        *,
        from_state: str,
        to_state: str,
        event_type: str,
    ) -> bool:
        if event_type not in PUBLICATION_EVENT_TYPE_VALUES:
            logger.error(
                "Refusing audited transition of attempt {} ({} -> {}): "
                "unknown event type {!r}.",
                attempt_id,
                from_state,
                to_state,
                event_type,
            )
            return False
        if not is_legal_publication_transition(from_state, to_state):
            logger.error(
                "Refusing illegal publication-attempt transition {} -> {} "
                "for attempt {} (event_type={!r}).",
                from_state,
                to_state,
                attempt_id,
                event_type,
            )
            return False
        return True

    def _write_audited_transition(
        self,
        attempt_id: int,
        *,
        from_state: str,
        to_state: str,
        event_type: str,
        details: dict[str, Any] | None,
        occurred_at: datetime | None,
        **fields: Any,
    ) -> bool:
        with self._session() as session:
            values: dict[str, Any] = {"state": to_state, **fields}
            result = session.execute(
                update(_PublicationAttemptModel)
                .where(
                    _PublicationAttemptModel.id == attempt_id,
                    _PublicationAttemptModel.state == from_state,
                )
                .values(**values)
            )
            if result.rowcount != 1:
                logger.info(
                    "CAS miss in audited transition of publication attempt {} "
                    "({} -> {}): already transitioned or nonexistent.",
                    attempt_id,
                    from_state,
                    to_state,
                )
                return False
            session.add(
                _PublicationEventModel(
                    publication_attempt_id=attempt_id,
                    event_type=event_type,
                    occurred_at=occurred_at or datetime.now(timezone.utc),
                    details=details,
                )
            )
            return True

    def publication_attempt_exists(self, article_id: int, refinery_id: str) -> bool:
        """Idempotency check: does a ``publication_attempts`` row already
        exist for this ``(article_id, refinery_id)`` pair?

        This — not a count — is the intended idempotency key for the Phase
        3b backfill: keying off ``COUNT(*) + 1`` for ``attempt_number``
        would make a re-run insert a second row instead of no-op'ing.
        """
        with self._session() as session:
            return bool(
                session.query(
                    session.query(_PublicationAttemptModel)
                    .filter_by(article_id=article_id, refinery_id=refinery_id)
                    .exists()
                ).scalar()
            )

    def get_publication_attempts_for_article(
        self, article_id: int
    ) -> list[PublicationAttemptView]:
        with self._session() as session:
            rows = (
                session.query(_PublicationAttemptModel)
                .filter(_PublicationAttemptModel.article_id == article_id)
                .order_by(_PublicationAttemptModel.attempt_number)
                .all()
            )
            return [_to_publication_attempt_view(r) for r in rows]

    def find_latest_publication_attempt_by_refinery_id(
        self, refinery_id: str
    ) -> PublicationAttemptView | None:
        """Newest attempt for a ``refinery_id`` (by attempt_number, then id —
        the same deterministic tie-break the dual-writes use), or ``None``.

        Used by callbacks that only know the webhook's ``publication_ids``
        (no ``article_id``) and by the Phase 5b reconciler.
        """
        with self._session() as session:
            row = (
                session.query(_PublicationAttemptModel)
                .filter(_PublicationAttemptModel.refinery_id == refinery_id)
                .order_by(
                    _PublicationAttemptModel.attempt_number.desc(),
                    _PublicationAttemptModel.id.desc(),
                )
                .first()
            )
            return _to_publication_attempt_view(row) if row is not None else None

    def list_stale_publication_attempts(
        self,
        *,
        older_than: datetime,
        state: str = "PR_CREATED",
        limit: int = 100,
    ) -> list[PublicationAttemptView]:
        """Attempts still in ``state`` whose ``started_at`` is strictly older
        than ``older_than``, oldest first (Phase 5b reconciler candidates)."""
        with self._session() as session:
            rows = (
                session.query(_PublicationAttemptModel)
                .filter(
                    _PublicationAttemptModel.state == state,
                    _PublicationAttemptModel.started_at < older_than,
                )
                .order_by(
                    _PublicationAttemptModel.started_at.asc(),
                    _PublicationAttemptModel.id.asc(),
                )
                .limit(limit)
                .all()
            )
            return [_to_publication_attempt_view(r) for r in rows]

    # ------------------------------------------------------------------
    # publication_events — append-only transition audit
    # ------------------------------------------------------------------

    def record_publication_event(
        self,
        publication_attempt_id: int,
        *,
        event_type: str,
        occurred_at: datetime | None = None,
        details: dict[str, Any] | None = None,
    ) -> PublicationEventView:
        """Append one event row. Raises ``ValueError`` for an unknown event
        type — a programming error, same convention as an invalid enum.

        Callers that record an event *alongside* a state change must use
        :meth:`apply_publication_transition` instead, so the two writes stay
        atomic.
        """
        if event_type not in PUBLICATION_EVENT_TYPE_VALUES:
            raise ValueError(f"Unknown publication event type: {event_type!r}")
        with self._session() as session:
            row = _PublicationEventModel(
                publication_attempt_id=publication_attempt_id,
                event_type=event_type,
                occurred_at=occurred_at or datetime.now(timezone.utc),
                details=details,
            )
            session.add(row)
            session.flush()
            return _to_publication_event_view(row)

    def get_publication_events_for_attempt(
        self, publication_attempt_id: int
    ) -> list[PublicationEventView]:
        with self._session() as session:
            rows = (
                session.query(_PublicationEventModel)
                .filter(
                    _PublicationEventModel.publication_attempt_id
                    == publication_attempt_id
                )
                .order_by(
                    _PublicationEventModel.occurred_at,
                    _PublicationEventModel.id,
                )
                .all()
            )
            return [_to_publication_event_view(r) for r in rows]

    # ------------------------------------------------------------------
    # Aggregates for the dashboard evidence read (Plan 060 / Phase 5c)
    # ------------------------------------------------------------------

    def count_publication_attempts_by_state(self) -> dict[str, int]:
        with self._session() as session:
            rows = (
                session.query(
                    _PublicationAttemptModel.state,
                    func.count(_PublicationAttemptModel.id),
                )
                .group_by(_PublicationAttemptModel.state)
                .all()
            )
            return {str(state): int(count) for state, count in rows}

    def oldest_attempt_started_at(self, state: str) -> datetime | None:
        """Oldest ``started_at`` among attempts in ``state``, or ``None``."""
        with self._session() as session:
            oldest: datetime | None = (
                session.query(func.min(_PublicationAttemptModel.started_at))
                .filter(_PublicationAttemptModel.state == state)
                .scalar()
            )
            return oldest

    def latest_publication_attempt_created_at(self) -> datetime | None:
        with self._session() as session:
            latest: datetime | None = session.query(
                func.max(_PublicationAttemptModel.created_at)
            ).scalar()
            return latest

    def count_publication_events_by_type(
        self, event_types: tuple[str, ...] | None = None
    ) -> dict[str, int]:
        with self._session() as session:
            query = session.query(
                _PublicationEventModel.event_type,
                func.count(_PublicationEventModel.id),
            )
            if event_types is not None:
                query = query.filter(_PublicationEventModel.event_type.in_(event_types))
            return {
                str(event_type): int(count)
                for event_type, count in query.group_by(
                    _PublicationEventModel.event_type
                ).all()
            }

    def count_publication_events_by_type_and_detail(
        self,
        event_types: tuple[str, ...],
        *,
        detail_key: str,
        detail_value: str,
    ) -> dict[str, int]:
        """Count events of ``event_types`` whose JSON ``details`` carry
        ``detail_key == detail_value``.

        Portable JSON path via SQLAlchemy subscript + ``as_string()``
        (``json_extract`` on SQLite, ``->>`` on PostgreSQL, same idiom as
        ``article_repository``); rows with missing/NULL ``details`` never
        match. Read aggregate for the dashboard health evidence (plan 149):
        among ``rejected`` rows, ``details.event == "validation_result"`` is
        the Content Guard callback payload — release-path rejections carry
        ``reason``/``failure_class`` and reconciler repairs carry
        ``source: legacy_projection`` instead, so neither matches.
        """
        with self._session() as session:
            rows = (
                session.query(
                    _PublicationEventModel.event_type,
                    func.count(_PublicationEventModel.id),
                )
                .filter(_PublicationEventModel.event_type.in_(event_types))
                .filter(
                    _PublicationEventModel.details[detail_key].as_string()
                    == detail_value
                )
                .group_by(_PublicationEventModel.event_type)
                .all()
            )
            return {str(event_type): int(count) for event_type, count in rows}

    def latest_publication_event_at(
        self, event_types: tuple[str, ...] | None = None
    ) -> datetime | None:
        with self._session() as session:
            query = session.query(func.max(_PublicationEventModel.occurred_at))
            if event_types is not None:
                query = query.filter(_PublicationEventModel.event_type.in_(event_types))
            latest: datetime | None = query.scalar()
            return latest

    # ------------------------------------------------------------------
    # editorial_decisions — append-only inserts (no CAS: genuinely
    # append-only, nothing transitions a decision in place)
    # ------------------------------------------------------------------

    def record_editorial_decision(
        self,
        *,
        decision_type: str,
        outcome: str,
        decided_at: datetime,
        article_id: int | None = None,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> EditorialDecisionView:
        with self._session() as session:
            row = _EditorialDecisionModel(
                article_id=article_id,
                decision_type=decision_type,
                outcome=outcome,
                reason=reason,
                decided_at=decided_at,
                details=details,
            )
            session.add(row)
            session.flush()
            view = _to_editorial_decision_view(row)
            logger.info(
                "Recorded editorial decision {} for article {} "
                "(decision_type={}, outcome={})",
                view.id,
                article_id,
                decision_type,
                outcome,
            )
            return view

    def editorial_decision_exists(self, article_id: int, decision_type: str) -> bool:
        """Idempotency check: does an ``editorial_decisions`` row already
        exist for this ``(article_id, decision_type)`` pair?"""
        with self._session() as session:
            return bool(
                session.query(
                    session.query(_EditorialDecisionModel)
                    .filter_by(article_id=article_id, decision_type=decision_type)
                    .exists()
                ).scalar()
            )

    def get_editorial_decisions_for_article(
        self, article_id: int
    ) -> list[EditorialDecisionView]:
        with self._session() as session:
            rows = (
                session.query(_EditorialDecisionModel)
                .filter(_EditorialDecisionModel.article_id == article_id)
                .order_by(_EditorialDecisionModel.decided_at)
                .all()
            )
            return [_to_editorial_decision_view(r) for r in rows]

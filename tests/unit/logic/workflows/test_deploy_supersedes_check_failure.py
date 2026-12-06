"""Plan 243: a merged-and-deployed PR completes its attempt after a failed check.

On 2026-12-06 six of six attempts rejected by a failed Content Guard run were
merged afterwards (#357, #358, #391, #406, #414, #483): the PR stayed open, a
broken link was fixed by hand, the PR merged and the site served the article,
while the backend kept it ``rejected`` because the deployed bytes no longer
matched the ``pr_created`` hash.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from news_collector.logic.workflows.publication_callbacks import (
    apply_publish_complete,
    apply_validation_result,
)
from tests.unit.logic.workflows import test_publication_callback_attempt_order as order
from tests.unit.logic.workflows.test_publication_callback_attempt_order import (  # noqa: F401 - pytest fixture
    DEPLOY_URL,
    _article,
    _attempts,
    _deploy,
    _event_types,
    _start_attempt,
    _validation,
)

FIXED = hashlib.sha256(b"same PR after the broken link was fixed").hexdigest()

# Shared fixture: the same seeded database as the callback-order tests.
db_manager = order.db_manager


def _failed_then_fixed(db, number=483):
    article_id = int(_article(db).id)
    attempt, ref = _start_attempt(
        db, article_id, pull_request_number=number, content=b"post with a dead link"
    )
    assert apply_validation_result(_validation(status="fail", refs=[ref]), db)[
        "updated"
    ]
    return article_id, attempt, ref, {**ref, "content_sha256": FIXED}


def _deployed_details(db, attempt_id):
    [event] = [
        e
        for e in db.lifecycle.get_publication_events_for_attempt(attempt_id)
        if e.event_type == "deployed"
    ]
    return event.details


def test_deploy_of_the_fixed_pr_completes_the_rejected_attempt(db_manager):
    article_id, attempt, ref, fixed_ref = _failed_then_fixed(db_manager)
    assert _article(db_manager).processing_status == "rejected"

    result = apply_publish_complete(_deploy([fixed_ref]), db_manager)

    article = _article(db_manager)
    assert result["updated"] == 1 and result["needs_attention"] is False
    assert _attempts(db_manager, article_id)[0].state == "COMPLETED"
    assert article.processing_status == "completed"
    assert article.published_url == DEPLOY_URL
    details = _deployed_details(db_manager, attempt.id)
    assert details["supersedes_check_failure"] is True
    assert details["content_drift"] == {
        "pr_created_sha256": ref["content_sha256"],
        "deployed_sha256": FIXED,
    }
    assert _event_types(db_manager, attempt.id) == [
        "pr_created",
        "rejected",
        "deployed",
    ]


def test_edited_pr_without_a_failed_check_also_completes(db_manager):
    article_id = int(_article(db_manager).id)
    attempt, ref = _start_attempt(
        db_manager, article_id, pull_request_number=500, content=b"as created"
    )

    result = apply_publish_complete(
        _deploy([{**ref, "content_sha256": FIXED}]), db_manager
    )

    assert result["updated"] == 1
    details = _deployed_details(db_manager, attempt.id)
    assert details["content_drift"]["pr_created_sha256"] == ref["content_sha256"]
    assert "supersedes_check_failure" not in details


def test_replay_keeps_the_real_deploy_time(db_manager):
    _, _, _, fixed_ref = _failed_then_fixed(db_manager)
    deployed_at = datetime(2026, 11, 9, 14, 50, tzinfo=timezone.utc)

    apply_publish_complete(_deploy([fixed_ref]), db_manager, occurred_at=deployed_at)

    published_at = _article(db_manager).published_at
    assert published_at.replace(tzinfo=timezone.utc) == deployed_at


def test_replaying_the_same_deploy_is_idempotent(db_manager):
    _, attempt, _, fixed_ref = _failed_then_fixed(db_manager)

    first = apply_publish_complete(_deploy([fixed_ref]), db_manager)
    second = apply_publish_complete(_deploy([fixed_ref]), db_manager)

    assert first["updated"] == 1 and second["updated"] == 0
    assert second["needs_attention"] is False
    assert _event_types(db_manager, attempt.id).count("deployed") == 1


def test_closed_unmerged_rejection_stays_terminal(db_manager):
    article_id = int(_article(db_manager).id)
    attempt, ref = _start_attempt(
        db_manager, article_id, pull_request_number=501, content=b"closed"
    )
    closed = db_manager.lifecycle.apply_reconciled_pull_request_outcome(
        attempt.id,
        target_state="REJECTED",
        evidence={"source": "github_reconciliation", "reason": "closed_unmerged"},
        deploy_url=None,
        occurred_at=datetime.now(timezone.utc),
    )
    assert closed.transitioned

    result = apply_publish_complete(
        _deploy([{**ref, "content_sha256": FIXED}]), db_manager
    )

    assert result["updated"] == 0 and result["conflicts"] == 1
    assert _attempts(db_manager, article_id)[0].state == "REJECTED"


def test_two_attempts_behind_one_pr_are_never_guessed(db_manager):
    article_id = int(_article(db_manager).id)
    _start_attempt(db_manager, article_id, pull_request_number=502, content=b"one")
    _start_attempt(db_manager, article_id, pull_request_number=502, content=b"two")
    ref = {
        "refinery_id": _attempts(db_manager, article_id)[0].refinery_id,
        "pull_request_number": 502,
        "content_sha256": FIXED,
    }

    result = apply_publish_complete(_deploy([ref]), db_manager)

    assert result["updated"] == 0 and result["needs_attention"] is True
    assert {a.state for a in _attempts(db_manager, article_id)} == {"PR_CREATED"}


def test_check_pass_still_requires_the_exact_bytes(db_manager):
    article_id = int(_article(db_manager).id)
    attempt, ref = _start_attempt(
        db_manager, article_id, pull_request_number=503, content=b"exact"
    )

    result = apply_validation_result(
        _validation(status="pass", refs=[{**ref, "content_sha256": FIXED}]),
        db_manager,
    )

    assert result["recorded"] == 0 and result["unmatched"] == 1
    assert "check_passed" not in _event_types(db_manager, attempt.id)

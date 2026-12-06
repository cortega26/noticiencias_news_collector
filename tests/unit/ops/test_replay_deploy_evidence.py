"""Plan 243: replay stored deploy evidence for check-rejected attempts."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from news_collector.logic.workflows.publication_callbacks import apply_validation_result
from news_collector.storage.models import WebhookReceipt
from scripts.ops import replay_deploy_evidence as script
from tests.unit.logic.workflows import test_publication_callback_attempt_order as order
from tests.unit.logic.workflows.test_publication_callback_attempt_order import (  # noqa: F401 - pytest fixture
    _article,
    _attempts,
    _deploy,
    _start_attempt,
    _validation,
)

DEPLOYED_AT = datetime(2026, 11, 9, 15, 31, tzinfo=timezone.utc)

# Shared fixture: the same seeded database as the callback-order tests.
db_manager = order.db_manager


def _rejected_with_stored_deploy(db, *, number=391, envelope=False):
    article_id = int(_article(db).id)
    _, ref = _start_attempt(db, article_id, pull_request_number=number, content=b"x")
    apply_validation_result(_validation(status="fail", refs=[ref]), db)
    fixed = {**ref, "content_sha256": hashlib.sha256(b"fixed").hexdigest()}
    payload = _deploy([fixed]).model_dump(mode="json")
    with db.get_session() as session:
        session.add(
            WebhookReceipt(
                delivery_key=f"id:v1:{number}:publish_complete",
                event_type="publish_complete",
                payload={"payload": payload} if envelope else payload,
                status="processed",
                received_at=DEPLOYED_AT,
            )
        )
    return article_id


def test_dry_run_reports_and_writes_nothing(db_manager, capsys):
    article_id = _rejected_with_stored_deploy(db_manager)

    assert script.run(db_manager, apply=False) == 0

    out = capsys.readouterr().out
    assert "check_rejected=1" in out and "pr=#391" in out and "dry-run" in out
    assert _attempts(db_manager, article_id)[0].state == "REJECTED"


def test_apply_completes_with_the_stored_deploy_time_and_is_idempotent(
    db_manager, capsys
):
    article_id = _rejected_with_stored_deploy(db_manager, envelope=True)

    assert script.run(db_manager, apply=True) == 0
    assert script.run(db_manager, apply=True) == 0

    article = _article(db_manager)
    assert _attempts(db_manager, article_id)[0].state == "COMPLETED"
    assert article.processing_status == "completed"
    assert article.published_at.replace(tzinfo=timezone.utc) == DEPLOYED_AT
    assert "check_rejected=0" in capsys.readouterr().out.splitlines()[-1]


def test_without_stored_deploy_the_rejection_stays(db_manager, capsys):
    article_id = int(_article(db_manager).id)
    _, ref = _start_attempt(db_manager, article_id, pull_request_number=7, content=b"y")
    apply_validation_result(_validation(status="fail", refs=[ref]), db_manager)

    assert script.run(db_manager, apply=True) == 0

    assert "no stored deploy" in capsys.readouterr().out
    assert _attempts(db_manager, article_id)[0].state == "REJECTED"

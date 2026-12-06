"""Plan 239: a sealed image-wait draft stranded by a resume failure is recoverable.

Runs 222-241 failed while resuming (contract guard), leaving the run ``failed``
but the checkpoint ``waiting_for_image``. The reconciler only reads
``waiting_for_image`` runs, so nothing retried them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from runpy import run_path

import pytest
from sqlalchemy import update

from news_collector.storage.models import Article, WorkflowRun
from news_collector.storage.publication_checkpoint_repository import (
    PublicationCheckpointRepository,
)
from tests.unit.storage.test_publication_checkpoint_repository import (  # noqa: F401 - pytest fixture
    manager,
    parked_request,
)

SCRIPT = "scripts/ops/requeue_stranded_publications.py"


def _strand(manager, run_id, *, error_code="publication_failed"):
    """What a resume failure leaves behind: run failed, checkpoint waiting."""
    with manager.get_session() as session:
        row = session.get(WorkflowRun, run_id)
        metadata = {
            **(row.run_metadata or {}),
            "summary": {"message": "Error procesando artículo: contrato"},
        }
        session.execute(
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(
                run_metadata=metadata,
                status="failed",
                error_code=error_code,
                error_detail="Extra inputs are not permitted",
                finished_at=datetime.now(timezone.utc),
            )
        )


def _add_run(manager, status, article_id=3822):
    with manager.get_session() as session:
        row = WorkflowRun(
            run_type="publication",
            status=status,
            started_at=datetime.now(timezone.utc),
            run_metadata={"article_id": article_id},
        )
        session.add(row)
        session.flush()
        return int(row.id)


def _add_source(manager, **overrides):
    now = datetime.now(timezone.utc)
    values = {
        "id": 3822,
        "title": "Roots and fungi",
        # Same text as the parked snapshot: only the overridden field differs.
        "content": "Las raíces intercambian nutrientes con los hongos del suelo.",
        "url": "https://example.org/roots",
        "source_id": "test",
        "source_name": "Test",
        "published_date": now,
        "collected_date": now,
    }
    values.update(overrides)
    with manager.get_session() as session:
        session.add(Article(**values))


def test_stranded_run_is_requeued_with_audit_and_becomes_resumable(manager):
    run_id, checkpoint = parked_request(manager)
    _strand(manager, run_id)
    repo = PublicationCheckpointRepository(manager)

    [decision] = repo.stranded_waits()
    assert decision.eligible, decision.reason
    assert decision.run_id == run_id and decision.article_ids == ("3822",)

    result = repo.requeue_stranded_wait(run_id, reason="test")

    assert result.eligible
    assert [rid for rid, _ in repo.waiting()] == [run_id]
    with manager.get_session() as session:
        row = session.get(WorkflowRun, run_id)
        assert (row.status, row.error_code, row.finished_at) == (
            "waiting_for_image",
            None,
            None,
        )
        [audit] = row.run_metadata["requeues"]
        summary = row.run_metadata["summary"]
    assert audit["previous_error_code"] == "publication_failed"
    # The GUI reads `summary`: it must describe the parked draft, not the
    # failure it recovered from (that moves to the audit entry).
    assert summary == {"waiting_for_image_count": 1}
    assert audit["previous_summary"]["message"].startswith("Error procesando")
    assert audit["reason"] == "test"
    # The sealed draft is untouched, so the resume needs no LLM.
    assert repo.load(run_id, "3822") == checkpoint
    assert repo.stranded_waits() == []


def test_requeue_is_idempotent(manager):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    repo = PublicationCheckpointRepository(manager)

    assert repo.requeue_stranded_wait(run_id, reason="first").eligible
    second = repo.requeue_stranded_wait(run_id, reason="second")

    assert not second.eligible
    assert "waiting_for_image" in second.reason


@pytest.mark.parametrize("newer_status", ["succeeded", "waiting_for_image", "running"])
def test_newer_run_for_the_same_article_blocks_requeue(manager, newer_status):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    newer = _add_run(manager, newer_status)

    decision = PublicationCheckpointRepository(manager).requeue_stranded_wait(
        run_id, reason="test"
    )

    assert not decision.eligible
    assert f"superseded by run {newer}" in decision.reason


def test_newer_failed_run_does_not_block_requeue(manager):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    _add_run(manager, "failed")

    assert (
        PublicationCheckpointRepository(manager)
        .requeue_stranded_wait(run_id, reason="test")
        .eligible
    )


def test_already_published_article_blocks_requeue(manager):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    _add_source(manager, published_url="https://noticiencias.com/raices")

    decision = PublicationCheckpointRepository(manager).requeue_stranded_wait(
        run_id, reason="test"
    )

    assert not decision.eligible
    assert "already published" in decision.reason


def test_changed_source_blocks_requeue(manager):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    _add_source(manager, title="A corrected headline for the source article")

    decision = PublicationCheckpointRepository(manager).requeue_stranded_wait(
        run_id, reason="test"
    )

    assert not decision.eligible
    assert "changed after the draft was sealed" in decision.reason


def test_failed_run_without_a_waiting_draft_is_not_listed(manager):
    _add_run(manager, "failed")
    assert PublicationCheckpointRepository(manager).stranded_waits() == []


def test_script_dry_run_reports_without_mutating(manager, capsys):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    script = run_path(SCRIPT)
    repo = PublicationCheckpointRepository(manager)

    assert script["run"](repo, [], apply=False, reason="test") == 0

    assert "ELIGIBLE (dry run)" in capsys.readouterr().out
    assert repo.waiting() == []


def test_script_apply_requeues_and_flags_unknown_run_ids(manager, capsys):
    run_id, _ = parked_request(manager)
    _strand(manager, run_id)
    script = run_path(SCRIPT)
    repo = PublicationCheckpointRepository(manager)

    assert script["run"](repo, [run_id], apply=True, reason="test") == 0
    assert "REQUEUED" in capsys.readouterr().out
    assert [rid for rid, _ in repo.waiting()] == [run_id]

    assert script["run"](repo, [run_id + 99], apply=True, reason="test") == 1

"""Unit tests for PublicationRunWorkflow (Plan 060 / Phase 4c).

Same conventions as `test_collection_run_workflow.py`: exercises the class
directly against a real SQLite DB; `_dispatch` is monkeypatched to a no-op
for the state-machine tests; the `_run` tests call `_run` synchronously with
a fake pipeline entry point so no real Refinery pipeline is touched.
"""

import inspect
import json
from datetime import datetime, timedelta, timezone

import pytest

from news_collector.contracts.admin import AdminRunProgress
from news_collector.logic.workflows.publication_run_workflow import (
    PublicationRunWorkflow,
)
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Base, WorkflowRun


@pytest.fixture
def db_manager(tmp_path):
    db_file = tmp_path / "publication_run_workflow.db"
    manager = DatabaseManager({"type": "sqlite", "path": db_file})
    Base.metadata.create_all(manager.engine)
    yield manager
    manager.close()


@pytest.fixture
def workflow(db_manager, tmp_path):
    return PublicationRunWorkflow(
        db_manager,
        lease_timeout_seconds=60,
        publication_attempts_dir=tmp_path / "attempts",
    )


# ---------------------------------------------------------------------------
# start() — request validation + single-flight
# ---------------------------------------------------------------------------


def test_start_requires_exactly_one_of_id_or_url(workflow, monkeypatch) -> None:
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    assert workflow.start().status == "invalid_request"
    assert (
        workflow.start(article_id=1, article_url="https://x").status
        == "invalid_request"
    )


def test_start_inserts_queued_row_and_dispatches(db_manager, workflow, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        workflow,
        "_dispatch",
        lambda run_id, **kw: seen.update(run_id=run_id, **kw),
    )

    result = workflow.start(article_id=42)

    assert result.status == "started"
    assert seen == {
        "run_id": result.run_id,
        "article_id": 42,
        "article_url": None,
    }
    with db_manager.get_session() as session:
        row = session.get(WorkflowRun, result.run_id)
        assert row.status == "queued"
        assert row.run_type == "publication"
        assert row.run_metadata["article_id"] == 42


def test_start_conflicts_when_a_publication_run_is_active(workflow, monkeypatch):
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    first = workflow.start(article_id=1)
    assert first.status == "started"

    second = workflow.start(article_url="https://example.com/x")
    assert second.status == "already_running"
    assert second.run_id == first.run_id


def test_a_collection_run_does_not_block_a_publication_run(db_manager, workflow):
    """The two single-flight indexes are independent — a collection run in
    flight must not 409 a publish."""
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="collection",
                status="running",
                started_at=datetime.now(timezone.utc),
            )
        )
        session.commit()

    import unittest.mock

    with unittest.mock.patch.object(workflow, "_dispatch"):
        result = workflow.start(article_id=7)
    assert result.status == "started"


# ---------------------------------------------------------------------------
# _run — maps run_publication_pipeline() -> succeeded / failed
# ---------------------------------------------------------------------------


def _write_attempt(dir_path, article_id, **fields):
    """Seed one attempt artifact. `generated_at` defaults to now — callers
    seed it after the run row exists, so it counts as that run's fresh
    evidence (plan 131 gates the merge on freshness); pass
    `generated_at=...` explicitly to simulate a stale/previous attempt."""
    dir_path.mkdir(parents=True, exist_ok=True)
    payload = {
        "article_id": str(article_id),
        "success": True,
        "stages": [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    (dir_path / f"{article_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_run_success_records_pr_url_from_the_attempt_summary(
    db_manager, workflow, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=99).run_id

    _write_attempt(
        tmp_path / "attempts",
        99,
        pr_url="https://github.com/org/noticiencias/pull/128",
        final_slug="crispr-milestone",
        failure_class=None,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: {"status": "success", "processed_count": 1},
        raising=False,
    )

    workflow._run(run_id, 99, None)

    status = workflow.get_status(run_id)
    assert status.run_status == "succeeded"
    assert status.summary["pr_url"] == "https://github.com/org/noticiencias/pull/128"
    assert status.summary["final_slug"] == "crispr-milestone"
    json.dumps(status.summary)  # persisted JSON-safe


def test_run_editorial_rejection_is_a_failed_run_that_keeps_the_reason(
    db_manager, workflow, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=5).run_id

    _write_attempt(
        tmp_path / "attempts",
        5,
        success=False,
        failure_class="editorial_policy",
        pr_url=None,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: {
            "status": "error",
            "processed_count": 0,
            "message": "Blocked by editorial policy: unverifiable claim",
            "error_code": "editorial_block",
        },
        raising=False,
    )

    workflow._run(run_id, 5, None)

    status = workflow.get_status(run_id)
    assert status.run_status == "failed"
    assert status.error_code == "editorial_block"
    assert "editorial policy" in (status.error_detail or "")
    assert status.summary["failure_class"] == "editorial_policy"


def test_run_does_not_close_the_shared_db(db_manager, workflow, monkeypatch) -> None:
    """Phase 4a lesson: whatever `_run` invokes must not dispose the
    process-wide engine. The pipeline entry point uses its own
    DatabaseManager, but pin the guarantee with a test."""
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=1).run_id
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: {"status": "success", "processed_count": 1},
        raising=False,
    )

    workflow._run(run_id, 1, None)

    assert db_manager.SessionLocal is not None
    with db_manager.get_session() as session:  # still usable
        assert session.get(WorkflowRun, run_id).status == "succeeded"


# ---------------------------------------------------------------------------
# lease recovery + status lookup
# ---------------------------------------------------------------------------


def test_recover_expired_leases_only_touches_publication_rows(db_manager, workflow):
    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=2)
    with db_manager.get_session() as session:
        session.add_all(
            [
                WorkflowRun(
                    run_type="publication",
                    status="running",
                    started_at=old,
                    heartbeat_at=old,
                ),
                WorkflowRun(
                    run_type="collection",
                    status="running",
                    started_at=old,
                    heartbeat_at=old,
                ),
            ]
        )
        session.commit()

    recovered = workflow.recover_expired_leases()

    assert len(recovered) == 1
    with db_manager.get_session() as session:
        rows = {r.run_type: r.status for r in session.query(WorkflowRun).all()}
    assert rows["publication"] == "interrupted"
    assert rows["collection"] == "running"  # untouched


def test_get_status_unknown_id_is_not_found_never_latest(
    db_manager, workflow, monkeypatch
):
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    workflow.start(article_id=1)  # a real row exists

    assert workflow.get_status(999999).status == "not_found"


# ---------------------------------------------------------------------------
# _read_attempt_for_id — keyed by RefineryEngine's own sanitiser
# ---------------------------------------------------------------------------


def test_read_attempt_for_id_uses_the_refinery_engine_sanitiser(workflow, tmp_path):
    """The file name must track `RefineryEngine._safe_publication_artifact_name`
    exactly — if that sanitiser changes, the read must follow, not silently
    stop matching and drop every `pr_url`."""
    from news_collector.logic.workflows.refinery_engine import RefineryEngine

    messy_id = "https://example.com/a?b=c&d=e"
    safe = RefineryEngine._safe_publication_artifact_name(messy_id)
    assert safe != messy_id  # sanity: the id really does need sanitising

    attempts = tmp_path / "attempts"
    attempts.mkdir(parents=True, exist_ok=True)
    (attempts / f"{safe}.json").write_text(
        json.dumps({"article_id": messy_id, "pr_url": "https://x/pull/7"}),
        encoding="utf-8",
    )

    got = workflow._read_attempt_for_id(messy_id)
    assert got is not None and got["pr_url"] == "https://x/pull/7"


# ---------------------------------------------------------------------------
# Signature-drift guard for the pipeline entry point `_run` calls.
# The `_run` tests fake it with `lambda **kw: ...`, which would swallow a
# renamed/removed parameter silently — bind the real signature instead.
# ---------------------------------------------------------------------------


def test_pipeline_entry_point_accepts_every_kwarg_run_passes() -> None:
    from news_collector.logic.workflows.publication_pipeline import (
        run_publication_pipeline,
    )

    inspect.signature(run_publication_pipeline).bind_partial(
        process_id="123",
        article_url=None,
        skip_visuals=False,
        dry_run=False,
    )


# ---------------------------------------------------------------------------
# Plan 106: `_run` delegates to the workflow-layer pipeline, never the UI.
# ---------------------------------------------------------------------------


def test_run_calls_pipeline_entry_point_with_expected_kwargs(
    db_manager, workflow, monkeypatch
) -> None:
    """`_run` forwards the serving-dispatch contract's kwargs
    (`process_id` as str, `article_url`, `skip_visuals=False`) to the
    pipeline entry point."""
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=42).run_id
    seen: dict = {}
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: seen.update(kw) or {"status": "noop", "processed_count": 0},
        raising=False,
    )

    workflow._run(run_id, 42, None)

    listener = seen.pop("stage_listener")
    progress_listener = seen.pop("progress_listener")
    assert seen.pop("checkpoint_run_id") == run_id
    assert seen.pop("checkpoint_repository") is workflow._checkpoints
    assert callable(listener)
    assert callable(progress_listener)
    assert seen == {"process_id": "42", "article_url": None, "skip_visuals": False}


def test_run_does_not_import_the_legacy_ui_module(
    db_manager, workflow, monkeypatch
) -> None:
    """Poison `apps.refinery.main` in `sys.modules` and prove the success
    path still completes — `_run` must resolve the pipeline without
    touching the legacy UI module."""
    import sys

    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=11).run_id
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: {"status": "success", "processed_count": 1},
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "apps.refinery.main", None)

    workflow._run(run_id, 11, None)

    assert workflow.get_status(run_id).run_status == "succeeded"


# ---------------------------------------------------------------------------
# Plan 078: start() reaps expired running leases (self-healing single-flight)
# ---------------------------------------------------------------------------


def test_start_reaps_expired_running_row(db_manager, workflow, monkeypatch) -> None:
    """A stale `running` row (dead owner, run-20 incident) is recovered on
    start instead of 409-blocking the new run forever."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=3600)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="publication",
                status="running",
                started_at=stale,
                heartbeat_at=stale,
            )
        )
        session.commit()
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    result = workflow.start(article_id=7)

    assert result.status == "started"
    with db_manager.get_session() as session:
        rows = session.query(WorkflowRun).order_by(WorkflowRun.id).all()
        assert [(row.id, row.status) for row in rows] == [
            (1, "interrupted"),
            (2, "queued"),
        ]


def test_start_leaves_fresh_queued_row_alone(db_manager, workflow, monkeypatch) -> None:
    """A fresh queued row may belong to a live concurrent start: it must
    survive start() untouched, and the second starter still gets 409."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(run_type="publication", status="queued", started_at=now)
        )
        session.commit()
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    result = workflow.start(article_id=7)

    assert result.status == "already_running"
    with db_manager.get_session() as session:
        rows = session.query(WorkflowRun).order_by(WorkflowRun.id).all()
        assert [(row.id, row.status) for row in rows] == [(1, "queued")]


def test_start_leaves_fresh_unbeaten_running_row_alone(
    db_manager, workflow, monkeypatch
) -> None:
    """A running row with no heartbeat yet but a fresh started_at may belong
    to a thread mid-transition (first beat lands ~60s in): reaping it would
    murder a live run AND break single-flight (the concurrent CI test caught
    exactly this). Only lease-old unbeaten rows are stale."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="publication",
                status="running",
                started_at=now,
                heartbeat_at=None,
            )
        )
        session.commit()
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    result = workflow.start(article_id=7)

    assert result.status == "already_running"
    with db_manager.get_session() as session:
        rows = session.query(WorkflowRun).order_by(WorkflowRun.id).all()
        assert [(row.id, row.status) for row in rows] == [(1, "running")]


def test_start_reaps_lease_old_unbeaten_running_row(
    db_manager, workflow, monkeypatch
) -> None:
    """A running row that never beat within a full lease is dead (a live
    run beats within ~60s of transitioning)."""
    old = datetime.now(timezone.utc) - timedelta(seconds=3600)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="publication",
                status="running",
                started_at=old,
                heartbeat_at=None,
            )
        )
        session.commit()
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    result = workflow.start(article_id=7)

    assert result.status == "started"
    with db_manager.get_session() as session:
        rows = session.query(WorkflowRun).order_by(WorkflowRun.id).all()
        assert [(row.id, row.status) for row in rows] == [
            (1, "interrupted"),
            (2, "queued"),
        ]


# ---------------------------------------------------------------------------
# Live progress + duration estimate for the admin GUI.
# ---------------------------------------------------------------------------


def test_stage_listener_records_progress_while_running(
    db_manager, workflow, monkeypatch
) -> None:
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=42).run_id
    snapshots: list[dict] = []
    event_snapshots: list[list] = []

    def fake_pipeline(**kw):
        kw["progress_listener"](
            AdminRunProgress(
                phase_key="image",
                phase_index=3,
                phase_count=6,
                step_key="image_resolution",  # gitleaks:allow (progress step identifier, not a credential)
                step_status="running",
            )
        )
        kw["stage_listener"]("42", "image_resolution", True)
        kw["stage_listener"]("42", "editor_refinement", True)
        status = workflow.get_status(run_id)
        snapshots.append(status.progress)
        event_snapshots.append(status.progress_events)
        return {"status": "noop", "processed_count": 0}

    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        fake_pipeline,
        raising=False,
    )

    workflow._run(run_id, 42, None)

    progress = snapshots[0]
    assert progress["stages"] == ["image_resolution", "editor_refinement"]
    assert progress["item_index"] == 0
    assert progress["item_count"] == 1
    assert progress["updated_at"]
    assert progress["phase_key"] == "image"
    assert progress["phase_index"] == 3
    assert progress["step_key"] == "image_resolution"
    assert progress["step_status"] == "running"
    assert event_snapshots[0]
    assert event_snapshots[0][-1].stages == ["image_resolution", "editor_refinement"]


def test_progress_write_failure_never_breaks_the_run(workflow, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(workflow._db, "get_session", boom)
    workflow.record_progress_stage(999, "image_resolution")  # must not raise
    workflow.record_progress(
        999,
        AdminRunProgress(
            phase_key="image",
            phase_index=3,
            phase_count=6,
            step_key="image_resolution",  # gitleaks:allow (progress step identifier, not a credential)
            step_status="running",
        ),
    )


def test_reset_progress_clears_previous_batch_item_step(
    db_manager, workflow, monkeypatch
) -> None:
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)
    run_id = workflow.start(article_id=42).run_id
    workflow.record_progress(
        run_id,
        AdminRunProgress(
            phase_key="editor",
            phase_index=1,
            phase_count=6,
            step_key="editor_refinement",  # gitleaks:allow (progress step identifier, not a credential)
            step_status="completed",
        ),
    )

    workflow._reset_progress(run_id, item_index=1, item_count=2)

    progress = workflow.get_status(run_id).progress
    assert progress["item_index"] == 1
    assert progress["item_count"] == 2
    assert progress["phase_key"] is None
    assert progress["step_key"] is None
    assert progress["step_status"] is None


def test_typical_seconds_is_median_of_recent_single_runs(db_manager, workflow) -> None:
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        for i, (seconds, mode) in enumerate(
            [(100, None), (200, None), (400, None), (5000, "batch")]
        ):
            session.add(
                WorkflowRun(
                    run_type="publication",
                    status="succeeded",
                    idempotency_key=f"typ-{i}",
                    started_at=now - timedelta(seconds=seconds + i),
                    finished_at=now - timedelta(seconds=i),
                    run_metadata={"summary": {"mode": mode}} if mode else {},
                )
            )
        session.add(
            WorkflowRun(
                run_type="publication",
                status="running",
                idempotency_key="typ-live",
                started_at=now,
            )
        )

    status = workflow.get_status(None)
    assert status.run_status == "running"
    assert status.typical_seconds == 200


def test_typical_seconds_ignores_a_batch_dominated_recent_window(
    db_manager, workflow
) -> None:
    """Recent batch successes must not starve the single-run sample.

    Regression (Codex P2 on #359): the history cap used to be applied before
    batches were discarded, so a window full of batch runs returned None even
    though older single-article runs existed.
    """
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        for i, seconds in enumerate((100, 300)):
            session.add(
                WorkflowRun(
                    run_type="publication",
                    status="succeeded",
                    idempotency_key=f"typ-single-{i}",
                    started_at=now - timedelta(seconds=seconds + 10_000),
                    finished_at=now - timedelta(seconds=10_000 + i),
                    run_metadata={},
                )
            )
        for i in range(35):
            session.add(
                WorkflowRun(
                    run_type="publication",
                    status="succeeded",
                    idempotency_key=f"typ-batch-{i}",
                    started_at=now - timedelta(seconds=5000 + i),
                    finished_at=now - timedelta(seconds=i),
                    run_metadata={"summary": {"mode": "batch"}},
                )
            )
        session.add(
            WorkflowRun(
                run_type="publication",
                status="running",
                idempotency_key="typ-live-2",
                started_at=now,
            )
        )

    status = workflow.get_status(None)
    assert status.run_status == "running"
    assert status.typical_seconds == 200


def test_start_stamps_runtime_commit_in_workflow_run_metadata(
    db_manager, workflow, monkeypatch
) -> None:
    """Plan 268: publication runs stamp the running checkout's commit SHA into
    WorkflowRun.run_metadata so deploy drift is immediately visible."""
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_run_workflow.get_runtime_commit",
        lambda: "a" * 40,
    )
    monkeypatch.setattr(workflow, "_dispatch", lambda *a, **k: None)

    started = workflow.start(article_id=11383)
    assert started.status == "started"
    with db_manager.get_session() as session:
        row = session.get(WorkflowRun, started.run_id)
        assert row is not None
        assert row.run_metadata["runtime_commit"] == "a" * 40

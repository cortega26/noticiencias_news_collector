from news_collector.logic.workflows.progress_history import (
    MAX_PROGRESS_EVENTS,
    append_progress_event,
    read_progress_events,
)


def test_progress_history_keeps_changed_steps_and_suppresses_duplicate_snapshots():
    metadata = {}
    progress = {
        "phase_key": "editor",
        "phase_index": 1,
        "phase_count": 6,
        "step_key": "editor_refinement",
        "step_status": "running",
        "item_index": 0,
        "item_count": 1,
    }

    append_progress_event(metadata, progress, recorded_at="2026-12-06T12:00:00+00:00")
    append_progress_event(metadata, progress, recorded_at="2026-12-06T12:00:01+00:00")
    append_progress_event(
        metadata,
        {**progress, "step_status": "completed"},
        recorded_at="2026-12-06T12:00:02+00:00",
    )

    events, truncated = read_progress_events(metadata)
    assert truncated is False
    assert [event.step_status for event in events] == ["running", "completed"]
    assert events[0].recorded_at == "2026-12-06T12:00:00+00:00"
    assert events[1].step_key == "editor_refinement"


def test_progress_history_caps_oldest_events_and_marks_truncation():
    metadata = {}
    for index in range(MAX_PROGRESS_EVENTS + 1):
        append_progress_event(
            metadata,
            {"step_key": f"step_{index}", "step_status": "running"},
            recorded_at=f"2026-12-06T12:{index // 60:02}:{index % 60:02}+00:00",
        )

    events, truncated = read_progress_events(metadata)
    assert len(events) == MAX_PROGRESS_EVENTS
    assert events[0].step_key == "step_1"
    assert events[-1].step_key == f"step_{MAX_PROGRESS_EVENTS}"
    assert truncated is True


def test_progress_history_reads_legacy_metadata_without_events():
    assert read_progress_events({"progress": {"step_key": "old_snapshot"}}) == (
        [],
        False,
    )


def test_progress_history_ignores_invalid_records_and_marks_the_log_incomplete():
    events, truncated = read_progress_events(
        {"progress_events": [{"step_key": "missing_timestamp"}]}
    )

    assert events == []
    assert truncated is True


def test_progress_tick_between_checkpoint_read_and_cas_loses_nothing(
    tmp_path, monkeypatch
):
    """Plan 237 progress events share run_metadata with the checkpoint CAS.

    A progress write that lands between the checkpoint's read and its
    compare-and-swap must cost one retry, never the draft or the event.
    """
    from news_collector.contracts.admin import AdminRunProgress
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunWorkflow,
    )
    from news_collector.storage import publication_checkpoint_repository as repo_mod
    from news_collector.storage.database import DatabaseManager
    from news_collector.storage.models import WorkflowRun
    from tests.unit.storage.test_publication_checkpoint_repository import parked_request

    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "interleave.db"})
    try:
        run_id, checkpoint = parked_request(db)
        with db.get_session() as session:
            session.get(WorkflowRun, run_id).status = "running"
        workflow = PublicationRunWorkflow(db, data_dir=tmp_path)
        real_update = repo_mod.update
        ticks = []

        def update_after_a_progress_tick(*args, **kwargs):
            if not ticks:
                ticks.append(1)
                workflow.record_progress(
                    run_id,
                    AdminRunProgress(
                        phase_key="editor", step_key="headlines", step_status="running"
                    ),
                )
            return real_update(*args, **kwargs)

        monkeypatch.setattr(repo_mod, "update", update_after_a_progress_tick)
        repository = repo_mod.PublicationCheckpointRepository(db)
        repository.save(run_id, checkpoint.model_copy(update={"status": "ready"}))

        assert ticks == [1]
        assert repository.load(run_id, "3822").status == "ready"
        with db.get_session() as session:
            metadata = session.get(WorkflowRun, run_id).run_metadata
        assert metadata["progress"]["step_key"] == "headlines"
        assert [e["step_key"] for e in metadata["progress_events"]] == ["headlines"]
    finally:
        db.close()

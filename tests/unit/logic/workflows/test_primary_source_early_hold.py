"""Plan 241: an article whose source links no primary source is held before the LLM.

Run 239 (2026-12-06) spent about 7 minutes of editor, critic and headline calls
on an article the final gate was always going to hold (`none_found`).
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from news_collector.logic.workflows.publication_pipeline import (
    validate_collector_payload,
)
from news_collector.logic.workflows.refinery_engine import RefineryEngine
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article
from news_collector.storage.publication_checkpoint_repository import (
    PublicationCheckpointRepository,
)
from tests.unit.editorial.test_editorial_draft import BODY, pipeline_agent


def _seeded_db(tmp_path, now):
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "hold.db"})
    with db.get_session() as session:
        session.add(
            Article(
                id=3822,
                title="How fungi help roots",
                url="https://example.org/fungi",
                content=BODY,
                summary=BODY[:300],
                source_id="test",
                source_name="Test",
                published_date=now,
                collected_date=now,
            )
        )
    return db


def _article(now):
    return {
        "id": 3822,
        "title": "How fungi help roots",
        "content": BODY,
        "summary": BODY[:300],
        "url": "https://example.org/fungi",
        "source_id": "test",
        "source_name": "Test",
        "category": "salud",
        "published_date": now,
        "image_url": None,
    }


def _engine(tmp_path, monkeypatch, resolution):
    now = datetime.now(timezone.utc)
    db = _seeded_db(tmp_path, now)
    repo = PublicationCheckpointRepository(db)
    run_id = repo.standalone(["3822"])
    agent, llm_calls = pipeline_agent(tmp_path, monkeypatch)
    config = SimpleNamespace(
        app=SimpleNamespace(
            editorial_mode="standard", policy_integrity_mode="disabled"
        ),
        paths={"data_dir": str(tmp_path)},
        github=SimpleNamespace(target_repo_url="https://example.org/site"),
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.refinery_engine.EditorialAuditor",
        lambda cfg: SimpleNamespace(
            get_cached_score=lambda _: None, should_run_fast=lambda *a: False
        ),
    )
    engine = RefineryEngine(
        db,
        MagicMock(),
        agent,
        config,
        contract_validator=validate_collector_payload,
        checkpoint_run_id=run_id,
        checkpoint_repository=repo,
    )
    engine.primary_source_resolver = lambda url: dict(resolution)
    target = tmp_path / "site"
    (target / "src/content/posts").mkdir(parents=True)
    return engine, _article(now), target, llm_calls, repo, run_id


def test_none_found_is_held_before_any_llm_call(tmp_path, monkeypatch):
    engine, article, target, llm_calls, repo, run_id = _engine(
        tmp_path, monkeypatch, {"status": "none_found", "links": []}
    )
    try:
        result = engine.process_articles([article], MagicMock(), target)
    finally:
        engine.close()

    [error] = result["errors"]
    assert error["error_code"] == "missing_primary_source"
    assert llm_calls == []
    assert repo.load(run_id, "3822") is None
    stages = {s.name: s for s in engine._last_publication_stages}
    assert stages["primary_source"].success is False
    assert stages["primary_source"].details["early"] is True


@pytest.mark.parametrize("status", ["fetch_failed", "self_primary"])
def test_unknown_or_primary_sources_reach_the_editor(tmp_path, monkeypatch, status):
    engine, article, target, llm_calls, _, _ = _engine(
        tmp_path, monkeypatch, {"status": status, "links": []}
    )
    try:
        engine.process_articles([article], MagicMock(), target)
    finally:
        engine.close()

    assert llm_calls  # never held early: unknown is not "no"


def test_resumed_snapshot_is_never_held_early(tmp_path, monkeypatch):
    """A snapshot that already carries a resolution skips the early hold."""
    engine, article, target, llm_calls, _, _ = _engine(
        tmp_path, monkeypatch, {"status": "resolved", "links": []}
    )
    snapshot = {
        **article,
        "primary_sources": [],
        "primary_evidence": [],
        "primary_resolution": "none_found",
        "source_first_party": False,
    }
    try:
        engine.process_articles([snapshot], MagicMock(), target)
    finally:
        engine.close()

    assert llm_calls
    stages = {s.name: s for s in engine._last_publication_stages or []}
    gate = stages.get("primary_source")
    assert gate is None or not gate.details.get("early")

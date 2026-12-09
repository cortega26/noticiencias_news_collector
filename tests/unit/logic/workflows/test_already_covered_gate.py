"""Plan 252: a study already published is held before any LLM call.

PR #497 (article 8534, Caltech) retold the Science study a post from
2026-10-29 (article 4773, Scientific American) had already covered.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from news_collector.logic.workflows.publication_pipeline import (
    validate_collector_payload,
)
from news_collector.logic.workflows.published_coverage import register_in_flight
from news_collector.logic.workflows.refinery_engine import RefineryEngine
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article
from news_collector.storage.publication_checkpoint_repository import (
    PublicationCheckpointRepository,
)
from tests.unit.editorial.test_editorial_draft import BODY, pipeline_agent

DOI = "10.1126/science.adz5646"
STUDY = {
    "status": "resolved",
    "links": [{"url": f"https://doi.org/{DOI}", "kind": "doi", "doi": DOI}],
}


def _post(posts_dir, slug, *, doi=DOI, refinery_id="4773", role="primary"):
    (posts_dir / f"{slug}.md").write_text(
        "---\n"
        f"title: Post {slug}\n"
        f"refinery_id: '{refinery_id}'\n"
        "sources:\n"
        "  - title: Oldest known Mars rock\n"
        f"    url: https://doi.org/{doi}\n"
        f"    doi: {doi}\n"
        f"    role: {role}\n"
        "---\n\nCuerpo.\n",
        encoding="utf-8",
    )


def _engine(tmp_path, monkeypatch, *, open_pr=False):
    now = datetime.now(timezone.utc)
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "covered.db"})
    with db.get_session() as session:
        session.add(
            Article(
                id=8534,
                title="A Rosetta Stone for Mars",
                url="https://example.org/mars",
                content=BODY,
                summary=BODY[:300],
                source_id="test",
                source_name="Test",
                published_date=now,
                collected_date=now,
            )
        )
        if open_pr:
            session.add(
                Article(
                    id=4773,
                    title="Oldest known Mars rock",
                    url="https://example.org/other",
                    source_id="test",
                    source_name="Test",
                    collected_date=now,
                    processing_status="publishing",
                )
            )
    if open_pr:
        # The PR of article 4773 is open: its post lives only on its branch.
        branch = tmp_path / "branch"
        branch.mkdir()
        _post(branch, "2026-12-07-otro-trozo-de-marte")
        register_in_flight(db, branch / "2026-12-07-otro-trozo-de-marte.md")
    repo = PublicationCheckpointRepository(db)
    run_id = repo.standalone(["8534"])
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
    engine.primary_source_resolver = lambda url: dict(STUDY)
    target = tmp_path / "site"
    (target / "src/content/posts").mkdir(parents=True)
    article = {
        "id": 8534,
        "title": "A Rosetta Stone for Mars",
        "content": BODY,
        "summary": BODY[:300],
        "url": "https://example.org/mars",
        "source_id": "test",
        "source_name": "Test",
        "category": "astronomia",
        "published_date": now,
        "image_url": None,
    }
    return engine, db, article, target, llm_calls


def _status(db, article_id):
    with db.get_session() as session:
        return session.get(Article, article_id).processing_status


def test_study_in_a_published_post_is_rejected_before_any_llm_call(
    tmp_path, monkeypatch
):
    engine, db, article, target, llm_calls = _engine(tmp_path, monkeypatch)
    _post(target / "src/content/posts", "2026-10-29-un-trozo-de-marte")
    try:
        result = engine.process_articles([article], MagicMock(), target)
        [error] = result["errors"]
        assert error["error_code"] == "already_covered"
        assert "2026-10-29-un-trozo-de-marte" in error["message"]
        assert llm_calls == []
        stages = {s.name: s for s in engine._last_publication_stages}
        assert stages["already_covered"].details["doi"] == DOI
        assert _status(db, 8534) == "rejected"
    finally:
        engine.close()


def test_study_with_an_open_pr_is_rejected(tmp_path, monkeypatch):
    engine, db, article, target, llm_calls = _engine(
        tmp_path, monkeypatch, open_pr=True
    )
    try:
        result = engine.process_articles([article], MagicMock(), target)
        [error] = result["errors"]
        assert error["error_code"] == "already_covered"
        assert "2026-12-07-otro-trozo-de-marte" in error["message"]
        assert llm_calls == []
    finally:
        engine.close()


def test_own_post_and_background_papers_do_not_block(tmp_path, monkeypatch):
    engine, db, article, target, llm_calls = _engine(tmp_path, monkeypatch)
    posts = target / "src/content/posts"
    _post(posts, "2026-11-25-own-earlier-draft", refinery_id="8534")
    _post(posts, "context-only", refinery_id="1", role="secondary")
    try:
        engine.process_articles([article], MagicMock(), target)
        stages = {s.name for s in engine._last_publication_stages or []}
        assert "already_covered" not in stages
        assert llm_calls, "the editor must run when nothing covers the study"
    finally:
        engine.close()


def test_doi_known_only_to_the_stored_screen_still_blocks(tmp_path, monkeypatch):
    # The contract guard strips primary_source_screen before the gate, and the
    # page may not be readable at publication time: the row still knows.
    engine, db, article, target, llm_calls = _engine(tmp_path, monkeypatch)
    engine.primary_source_resolver = lambda url: {"status": "fetch_failed", "links": []}
    with db.get_session() as session:
        session.get(Article, 8534).article_metadata = {
            "primary_source_screen": {"status": "resolved", "dois": [DOI]}
        }
    _post(target / "src/content/posts", "2026-10-29-un-trozo-de-marte")
    try:
        result = engine.process_articles([article], MagicMock(), target)
        [error] = result["errors"]
        assert error["error_code"] == "already_covered"
        assert llm_calls == []
    finally:
        engine.close()

"""Plan 252: the export never offers a study the site already published."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from news_collector.logic.workflows.published_coverage import sync_published_posts
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article
from news_collector.system import reporting

DOI = "10.1126/science.adz5646"


@pytest.fixture
def system(tmp_path, monkeypatch):
    monkeypatch.setattr(
        reporting,
        "get_runtime_config",
        lambda: SimpleNamespace(
            scoring_config={"candidate_max_age_days": 30, "reranker_seed": 42}
        ),
    )
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "export.db"})
    now = datetime.now(timezone.utc)
    with db.get_session() as session:
        for article_id, doi in ((8534, f'{DOI}"'), (8600, "10.1/new-study")):
            session.add(
                Article(
                    id=article_id,
                    title=f"title {article_id}",
                    url=f"https://example.org/{article_id}",
                    summary="summary",
                    content="content",
                    source_id=f"s{article_id}",
                    source_name="S",
                    collected_date=now,
                    published_date=now,
                    processing_status="completed",
                    final_score=0.9,
                    doi=doi,
                )
            )
    yield SimpleNamespace(is_initialized=True, db_manager=db, logger=None)
    db.close()


def _ids(system):
    return [a["id"] for a in reporting.export_latest_articles(system)["articles"]]


def test_covered_study_is_left_out_of_the_export(system, tmp_path):
    posts = tmp_path / "posts"
    posts.mkdir()
    (posts / "2026-10-29-un-trozo-de-marte.md").write_text(
        "---\nrefinery_id: '4773'\nsources:\n"
        f"  - title: A Martian meteorite\n    doi: {DOI}\n    role: primary\n"
        "---\n\nCuerpo.\n",
        "utf-8",
    )
    assert sorted(_ids(system)) == [8534, 8600]
    sync_published_posts(system.db_manager, posts)
    assert _ids(system) == [8600]


def test_unreadable_registry_is_loud_but_does_not_stop_the_export(system, monkeypatch):
    def broken(_db):
        raise RuntimeError("registry down")

    monkeypatch.setattr(
        "news_collector.logic.workflows.published_coverage.load_registry", broken
    )
    log = MagicMock()
    monkeypatch.setattr(reporting, "logger", log)
    assert sorted(_ids(system)) == [8534, 8600]
    assert "registry down" in log.error.call_args.args[0]

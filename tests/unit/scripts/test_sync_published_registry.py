"""Plan 252: the backfill command for the registry of published posts."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from news_collector.logic.workflows.published_coverage import load_registry
from news_collector.storage.database import DatabaseManager

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/ops/sync_published_registry.py"
spec = importlib.util.spec_from_file_location("sync_published_registry", SCRIPT)
assert spec is not None and spec.loader is not None
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


@pytest.fixture
def db(tmp_path, monkeypatch):
    manager = DatabaseManager({"type": "sqlite", "path": tmp_path / "sync.db"})
    monkeypatch.setattr(script, "get_database_manager", lambda: manager)
    yield manager
    manager.close()


def test_backfill_records_the_posts_and_reports_the_count(db, tmp_path, capsys):
    posts = tmp_path / "posts"
    posts.mkdir()
    (posts / "2026-10-29-marte.md").write_text(
        "---\nrefinery_id: '4773'\nsources:\n"
        "  - title: A\n    doi: 10.1126/science.adz5646\n    role: primary\n"
        "---\n\nCuerpo.\n",
        "utf-8",
    )
    assert script.main(["--posts-dir", str(posts)]) == 0
    assert "1 posts en main, 1 con DOI" in capsys.readouterr().out
    assert [p.slug for p in load_registry(db)] == ["2026-10-29-marte"]


def test_wrong_path_fails_without_touching_the_registry(db, tmp_path, capsys):
    assert script.main(["--posts-dir", str(tmp_path / "missing")]) == 2
    (tmp_path / "empty").mkdir()
    assert script.main(["--posts-dir", str(tmp_path / "empty")]) == 1
    assert "sin posts" in capsys.readouterr().err

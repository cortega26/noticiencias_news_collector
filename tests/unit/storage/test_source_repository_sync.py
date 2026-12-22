"""Unit tests for SourceRepository.initialize_sources sync invariants."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from news_collector.config.sources import ALL_SOURCES
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Base, Source


def test_initialize_sources_deactivates_blacklisted_and_recovers_migrated_url(
    tmp_path: Path,
) -> None:
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "sources_sync.db"})
    Base.metadata.create_all(db.engine)
    try:
        db.initialize_sources(
            {
                "arxiv_ai": {
                    "name": "arXiv AI/ML",
                    "url": "http://export.arxiv.org/rss/cs.AI+cs.LG+cs.CL+cs.CV",
                    "credibility_score": 0.7,
                    "category": "artificial_intelligence",
                },
                "dead_feed": {
                    "name": "Dead Feed",
                    "url": "https://example.org/dead.xml",
                    "credibility_score": 0.8,
                    "category": "science",
                },
                "still_broken": {
                    "name": "Still Broken",
                    "url": "https://example.org/broken.xml",
                    "credibility_score": 0.8,
                    "category": "science",
                },
            }
        )

        # Simulate prior circuit-breaker failures on arxiv_ai and still_broken
        with db.get_session() as session:
            for sid in ("arxiv_ai", "still_broken"):
                src = session.query(Source).filter_by(id=sid).one()
                src.is_active = False
                src.status = "disabled"
                src.consecutive_failures = 46
                src.error_message = "HTTP 403 Forbidden"
                src.suppressed_until = datetime.now(timezone.utc) + timedelta(hours=6)
                src.suppression_reason = "403"
                src.auto_suppressed = True
                src.feed_etag = '"stale-etag"'
                src.feed_last_modified = "Mon, 01 Jan 2026 00:00:00 GMT"
            session.commit()

        # Sync updated config: migrate arxiv_ai URL, quarantine dead_feed, keep still_broken URL
        db.initialize_sources(
            {
                "arxiv_ai": {
                    "name": "arXiv AI/ML",
                    "url": "https://rss.arxiv.org/rss/cs.AI+cs.LG+cs.CL+cs.CV",
                    "credibility_score": 0.7,
                    "category": "artificial_intelligence",
                },
                "dead_feed": {
                    "name": "Dead Feed",
                    "url": "https://example.org/dead.xml",
                    "credibility_score": 0.8,
                    "category": "science",
                    "blacklisted": True,
                    "blacklist_reason": "HTTP 410 Gone",
                    "blacklisted_date": "2026-12-22",
                },
                "still_broken": {
                    "name": "Still Broken",
                    "url": "https://example.org/broken.xml",
                    "credibility_score": 0.8,
                    "category": "science",
                },
                "new_blacklisted": {
                    "name": "New Blacklisted",
                    "url": "https://example.org/new_bl.xml",
                    "credibility_score": 0.5,
                    "category": "science",
                    "blacklisted": True,
                    "blacklist_reason": "Quarantined on creation",
                },
            }
        )

        with db.get_session() as session:
            arxiv = session.query(Source).filter_by(id="arxiv_ai").one()
            assert arxiv.url == "https://rss.arxiv.org/rss/cs.AI+cs.LG+cs.CL+cs.CV"
            assert arxiv.is_active is True
            assert arxiv.status == "healthy"
            assert arxiv.consecutive_failures == 0
            assert arxiv.error_message is None
            assert arxiv.suppressed_until is None
            assert arxiv.auto_suppressed is False
            assert arxiv.feed_etag is None
            assert arxiv.feed_last_modified is None

            dead = session.query(Source).filter_by(id="dead_feed").one()
            assert dead.blacklisted is True
            assert dead.is_active is False

            unchanged = session.query(Source).filter_by(id="still_broken").one()
            assert unchanged.is_active is False
            assert unchanged.consecutive_failures == 46

            new_bl = session.query(Source).filter_by(id="new_blacklisted").one()
            assert new_bl.blacklisted is True
            assert new_bl.is_active is False
    finally:
        db.close()


def test_source_repository_upsert_toggle_and_delete(tmp_path: Path) -> None:
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "sources_crud.db"})
    Base.metadata.create_all(db.engine)
    try:
        repo = db.sources
        assert repo.set_source_active("missing", False) is False
        assert repo.delete_source("missing") is False

        assert repo.upsert_source(
            "custom_src",
            {
                "name": "Custom Source",
                "url": "https://example.org/rss.xml",
                "credibility_score": 0.9,
                "category": "physics",
                "update_frequency": "daily",
            },
        )
        assert repo.upsert_source(
            "custom_src",
            {
                "name": "Custom Source Renamed",
                "url": "https://example.org/v2.xml",
            },
        )
        assert repo.set_source_active("custom_src", False) is True

        with db.get_session() as session:
            src = session.query(Source).filter_by(id="custom_src").one()
            assert src.name == "Custom Source Renamed"
            assert src.url == "https://example.org/v2.xml"
            assert src.is_active is False

        assert repo.delete_source("custom_src") is True
        assert repo.delete_source("custom_src") is False
    finally:
        db.close()


def test_arxiv_ai_uses_https_rss_arxiv_org() -> None:
    assert (
        ALL_SOURCES["arxiv_ai"]["url"]
        == "https://rss.arxiv.org/rss/cs.AI+cs.LG+cs.CL+cs.CV"
    )
